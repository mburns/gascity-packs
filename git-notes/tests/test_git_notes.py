"""Integration tests for the git-notes pack.

These tests use disposable git repositories, isolated HOME/Git configuration,
local bare remotes and a fake gc bead-store responder (fixtures captured from
real Beads JSON). A live-gc test lives in test_git_notes_live_gc.py and skips unless
GC_TEST_BIN is set.
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest


PACK_DIR = Path(__file__).resolve().parents[1]
SCRIPT = PACK_DIR / "assets" / "scripts" / "git-notes"
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def closed_bead(bead_id: str, commits: list[str]) -> dict:
    bead = fixture("bead-closed.json")
    bead["id"] = bead_id
    bead["metadata"] = {
        "gc.work_commit": commits[0],
        "forgejo_pr_head_sha": commits[1] if len(commits) > 1 else "",
        "gc.work_branch": "forgejo/issue-123",
        "gc.work_outcome": "shipped",
    }
    return bead


def open_bead(bead_id: str, commit: str | None = None) -> dict:
    bead = fixture("bead-open.json")
    bead["id"] = bead_id
    if commit is not None:
        bead["metadata"] = {**bead.get("metadata", {}), "gc.work_commit": commit}
    return bead


FAKE_GC = """#!/usr/bin/env bash
set -u
args=("$@")
city=""
i=0
while [ $i -lt ${#args[@]} ]; do
  case "${args[$i]}" in
    --city) city="${args[$((i+1))]:-}"; i=$((i+2)) ;;
    --city=*) city="${args[$i]#--city=}"; i=$((i+1)) ;;
    *) break ;;
  esac
done
if [ "${args[$i]:-}" = "rig" ] && [ "${args[$((i+1))]:-}" = "list" ]; then
  if [ -n "${FAKE_RIGS_JSON:-}" ] && [ -f "${FAKE_RIGS_JSON}" ]; then
    cat "$FAKE_RIGS_JSON"
    exit 0
  fi
  echo '{"rigs":[]}'
  exit 0
fi
if [ "${args[$i]:-}" = "bd" ]; then
  i=$((i+1))
  rig=""
  while [ $i -lt ${#args[@]} ]; do
    case "${args[$i]}" in
      --rig) rig="${args[$((i+1))]:-}"; i=$((i+2)) ;;
      --rig=*) rig="${args[$i]#--rig=}"; i=$((i+1)) ;;
      *) break ;;
    esac
  done
  [ -n "$rig" ] && echo "gc bd: answering from the rig \"$rig\" store" >&2
  file=""
  if [ -n "$rig" ] && [ -n "${FAKE_BEADS_DIR:-}" ]; then
    file="$FAKE_BEADS_DIR/$rig.json"
  else
    file="${FAKE_BEADS_JSON:-}"
  fi
  bd_args=("${args[@]:$i}")
  cmd=""; id=""
  for ((j=0; j<${#bd_args[@]}; j++)); do
    case "${bd_args[$j]}" in
      show) cmd=show; if [ $((j+1)) -lt ${#bd_args[@]} ]; then id="${bd_args[$((j+1))]}"; fi; break ;;
      list) cmd=list; break ;;
    esac
  done
  if [ -z "$file" ] || [ ! -f "$file" ]; then
    echo '{"error":"bead store unavailable"}' >&2
    exit 3
  fi
  case "$cmd" in
    show)
      out=$(jq -c --arg id "$id" '[.[] | select(.id==$id)]' "$file" 2>/dev/null)
      if [ "$out" = "[]" ] || [ -z "$out" ]; then
        echo '{"error":"no issues found matching the provided IDs","schema_version":1}'
        echo "Issue $id not found" >&2
        exit 1
      fi
      echo "$out"
      exit 0
      ;;
    list)
      cat "$file"
      exit 0
      ;;
  esac
  echo "fake gc: unsupported bd invocation: ${bd_args[*]}" >&2
  exit 2
fi
echo "fake gc: unsupported invocation: $*" >&2
exit 2
"""


class Sandbox:
    def __init__(self, root: Path):
        self.root = root
        self.home = root / "home"
        self.bin = root / "bin"
        self.home.mkdir(parents=True, exist_ok=True)
        self.bin.mkdir(parents=True, exist_ok=True)
        self.beads = root / "beads.json"
        gc = self.bin / "gc"
        gc.write_text(FAKE_GC, encoding="utf-8")
        gc.chmod(0o755)
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("GC_", "BEADS_", "GIT_"))
        }
        env.update(
            {
                "HOME": str(self.home),
                "PATH": f"{self.bin}:{os.environ.get('PATH', '')}",
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": str(self.home / ".gitconfig"),
                "GIT_AUTHOR_NAME": "Test User",
                "GIT_AUTHOR_EMAIL": "test@example.com",
                "GIT_COMMITTER_NAME": "Test User",
                "GIT_COMMITTER_EMAIL": "test@example.com",
                "GIT_TERMINAL_PROMPT": "0",
                "GC_PACK_DIR": str(PACK_DIR),
            }
        )
        (self.home / ".gitconfig").write_text(
            "[user]\n\tname = Test User\n\temail = test@example.com\n",
            encoding="utf-8",
        )
        self.env = env
        self.env["FAKE_BEADS_JSON"] = str(self.beads)

    def write_beads(self, beads: list[dict], path: Path | None = None) -> Path:
        target = path or self.beads
        target.write_text(json.dumps(beads, indent=2), encoding="utf-8")
        return target

    def repo(
        self, name: str = "repo", files: dict[str, str] | None = None
    ) -> tuple[Path, list[str]]:
        repo = self.root / name
        repo.mkdir(parents=True, exist_ok=True)
        git(repo, "init", "-q", "-b", "main", env=self.env)
        commits: list[str] = []
        for filename, content in (
            files or {"a.txt": "one\n", "b.txt": "two\n"}
        ).items():
            path = repo / filename
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            git(repo, "add", "--", filename, env=self.env)
            git(repo, "commit", "-q", "-m", f"add {filename}", env=self.env)
            commits.append(git(repo, "rev-parse", "HEAD", env=self.env).strip())
        return repo, commits

    def run(
        self,
        repo: Path | str,
        *args: str,
        env: dict | None = None,
        input_text: str | None = None,
        check: bool = False,
        script: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        run_env = dict(self.env)
        if env:
            run_env.update(env)
        result = subprocess.run(
            [str(script or SCRIPT), *args],
            cwd=str(repo),
            env=run_env,
            input=input_text,
            text=True,
            capture_output=True,
            timeout=120,
        )
        if check and result.returncode != 0:
            raise AssertionError(
                f"git-notes {' '.join(args)} exited {result.returncode}\n"
                f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
            )
        return result

    def json(
        self,
        repo: Path | str,
        *args: str,
        env: dict | None = None,
        input_text: str | None = None,
    ) -> dict:
        if "--" in args:
            idx = args.index("--")
            args = (*args[:idx], "--json", *args[idx:])
        else:
            args = (*args, "--json")
        result = self.run(repo, *args, env=env, input_text=input_text, check=True)
        return json.loads(result.stdout)

    def init_repo(
        self,
        repo: Path | str,
        *,
        project: str = "demo",
        store: str = "demo-store",
        remote: str | None = None,
        rig: str | None = None,
        env: dict | None = None,
    ) -> None:
        args = ["init", "--project", project, "--store", store]
        if remote:
            args += ["--remote", remote]
        if rig:
            args += ["--rig", rig]
        self.run(repo, *args, env=env, check=True)


def git(
    repo: Path | str, *args: str, env: dict | None = None, check: bool = True
) -> str:
    run_env = dict(os.environ)
    if env:
        run_env.update(env)
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        env=run_env,
        text=True,
        capture_output=True,
        timeout=120,
    )
    if check and result.returncode != 0:
        raise AssertionError(
            f"git {' '.join(args)} exited {result.returncode}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result.stdout


def ref_tip(repo: Path, ref: str) -> str:
    result = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "rev-parse",
            "--verify",
            "--quiet",
            f"{ref}^{{commit}}",
        ],
        text=True,
        capture_output=True,
    )
    return result.stdout.strip()


def note_text(repo: Path, ref: str, commit: str) -> str:
    return git(repo, "notes", f"--ref={ref}", "show", commit).strip()


def events_for(
    repo: Path, ref: str = "refs/notes/gascity-events"
) -> dict[str, list[dict]]:
    """Return {commit: [event, ...]} from a notes ref."""
    result = subprocess.run(
        ["git", "-C", str(repo), "notes", f"--ref={ref}", "list"],
        text=True,
        capture_output=True,
    )
    if result.returncode != 0:
        return {}
    out: dict[str, list[dict]] = {}
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        _, commit = line.split()
        text = git(repo, "notes", f"--ref={ref}", "show", commit)
        out[commit] = [json.loads(x) for x in text.splitlines() if x.strip()]
    return out


def all_events(repo: Path, ref: str = "refs/notes/gascity-events") -> list[dict]:
    out: list[dict] = []
    for events in events_for(repo, ref).values():
        out.extend(events)
    return out


def snapshot_git_state(repo: Path, env: dict, user_commit: str = "HEAD") -> dict:
    return {
        "head": git(repo, "rev-parse", "HEAD", env=env),
        "status": git(
            repo, "status", "--porcelain=v1", "--untracked-files=all", env=env
        ),
        "index": git(repo, "ls-files", "-s", env=env),
        "config": git(repo, "config", "--local", "--list", env=env),
        "notes": git(
            repo,
            "for-each-ref",
            "--format=%(refname) %(objectname)",
            "refs/notes",
            env=env,
        ),
        "user_note": git(repo, "notes", "show", user_commit, env=env, check=False),
    }


@pytest.fixture
def sb(tmp_path: Path) -> Sandbox:
    return Sandbox(tmp_path)


# --- storage, lifecycle and noninterference --------------------------------


def test_register_add_show_context_preserves_source_and_user_notes(sb: Sandbox) -> None:
    repo, (c1, c2) = sb.repo()
    sb.write_beads([open_bead("demo-1")])
    # Pre-existing unrelated notes and hooks must be preserved.
    git(repo, "notes", "add", "-m", "user note", c1, env=sb.env)
    hooks = repo / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    (hooks / "post-commit").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    sb.init_repo(repo)
    before = snapshot_git_state(repo, sb.env, c1)

    reg = sb.json(repo, "register", "--bead", "demo-1", c1, c2)
    assert reg["added"] == 2
    assert set(reg["commits"]) == {c1, c2}
    assert reg["changed"] is True

    dec = sb.json(
        repo,
        "add",
        "--bead",
        "demo-1",
        "--kind",
        "decision",
        "--key",
        "pool-limit",
        "--agent",
        "worker-1",
        "--session",
        "sess-1",
        c2,
        "--text",
        "Cap the pool at eight.",
    )
    assert dec["added"] == 1
    assert dec["event"]["commit"] == c2
    assert dec["event"]["agent"] == "worker-1"

    show = sb.json(repo, "show", c2)
    assert show["commit"] == c2
    kinds = {r["kind"] for r in show["records"]}
    assert kinds == {"registration", "decision"}
    assert all(r["scope"] == "public" for r in show["records"])
    assert show["summary"] and "Cap the pool at eight." in show["summary"]

    bead = sb.json(repo, "bead", "demo-1")
    assert len(bead["records"]) == 3
    assert {r["commit"] for r in bead["records"]} == {c1, c2}

    ctx = sb.json(
        repo, "context", "--limit", "10", "--max-bytes", "4096", "--", "a.txt"
    )
    assert [r["commit"] for r in ctx["records"]] == [c1]
    assert ctx["records"][0]["bead"] == "demo-1"
    assert ctx["truncated"] is False

    # Git-only inspection works without the pack.
    assert "registered bead demo-1" in note_text(repo, "refs/notes/gascity-events", c2)
    assert "Cap the pool at eight." in note_text(repo, "refs/notes/gascity", c2)
    human_log = git(repo, "log", "--notes=gascity", "--format=%N", "-1", c2, env=sb.env)
    assert "Cap the pool at eight." in human_log

    after = snapshot_git_state(repo, sb.env, c1)
    assert after["head"] == before["head"]
    assert after["status"] == before["status"]
    assert after["index"] == before["index"]
    assert after["config"] == before["config"]
    assert after["user_note"] == before["user_note"] == "user note\n"
    assert (hooks / "post-commit").read_text() == "#!/bin/sh\nexit 0\n"

    # Idempotent retry: ref tips stay unchanged.
    ev_tip = ref_tip(repo, "refs/notes/gascity-events")
    sum_tip = ref_tip(repo, "refs/notes/gascity")
    again = sb.json(repo, "register", "--bead", "demo-1", c1, c2)
    assert again["added"] == 0 and again["unchanged"] == 2 and again["changed"] is False
    again2 = sb.json(
        repo,
        "add",
        "--bead",
        "demo-1",
        "--kind",
        "decision",
        "--key",
        "pool-limit",
        "--agent",
        "worker-1",
        "--session",
        "sess-1",
        c2,
        "--text",
        "Cap the pool at eight.",
    )
    assert again2["added"] == 0 and again2["changed"] is False
    assert ref_tip(repo, "refs/notes/gascity-events") == ev_tip
    assert ref_tip(repo, "refs/notes/gascity") == sum_tip

    # Same ID with conflicting content surfaces a conflict and preserves both.
    conflict = sb.run(
        repo,
        "add",
        "--bead",
        "demo-1",
        "--kind",
        "decision",
        "--key",
        "pool-limit",
        c2,
        "--text",
        "Cap the pool at ten.",
    )
    assert conflict.returncode == 1
    assert "conflict" in conflict.stderr.lower()
    assert ref_tip(repo, "refs/notes/gascity-events") == ev_tip
    conflicts_dir = (
        Path(
            git(
                repo,
                "rev-parse",
                "--path-format=absolute",
                "--git-common-dir",
                env=sb.env,
            ).strip()
        )
        / "gascity-notes"
        / "conflicts"
    )
    assert list(conflicts_dir.glob("evt-*.json"))

    # Validation happens before writing: missing bead and bad revision write nothing.
    missing = sb.run(repo, "register", "--bead", "demo-missing", c1)
    assert missing.returncode == 2
    assert ref_tip(repo, "refs/notes/gascity-events") == ev_tip
    bad_rev = sb.run(repo, "register", "--bead", "demo-1", "no-such-rev")
    assert bad_rev.returncode == 2
    assert ref_tip(repo, "refs/notes/gascity-events") == ev_tip

    # A command wrapper works without GC_PACK_DIR set (direct entrypoint fallback).
    no_pack_env = {k: v for k, v in sb.env.items() if k != "GC_PACK_DIR"}
    wrapper = sb.run(
        repo,
        c2,
        "--json",
        env=no_pack_env,
        script=PACK_DIR / "commands" / "show" / "run.sh",
    )
    assert wrapper.returncode == 0, wrapper.stderr
    assert json.loads(wrapper.stdout)["commit"] == c2


def test_show_and_bead_missing_data_are_successful_empty_results(sb: Sandbox) -> None:
    repo, (c1, _) = sb.repo()
    show = sb.json(repo, "show", c1)
    assert show["records"] == []
    assert show["summary"] is None
    bead = sb.json(repo, "bead", "unknown-1")
    assert bead["records"] == []
    ctx = sb.json(repo, "context", "--", "does-not-exist.txt")
    assert ctx["records"] == [] and ctx["truncated"] is False
    bad = sb.run(repo, "show", "does-not-exist")
    assert bad.returncode == 2
    # register without initialization is invalid input.
    sb.write_beads([open_bead("demo-1")])
    res = sb.run(repo, "register", "--bead", "demo-1", c1)
    assert res.returncode == 2


def test_context_handles_hostile_paths_text_and_byte_budget(sb: Sandbox) -> None:
    sb.write_beads([open_bead("bead-a"), open_bead("bead-b")])
    repo = sb.root / "ctx-repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main", env=sb.env)
    literal = "--weird [x] ünï.txt"
    globbed = "--weird x ünï.txt"
    (repo / literal).write_text("literal\n", encoding="utf-8")
    git(repo, "add", "--", literal, env=sb.env)
    git(repo, "commit", "-q", "-m", "literal path", env=sb.env)
    c_literal = git(repo, "rev-parse", "HEAD", env=sb.env).strip()
    (repo / globbed).write_text("globbed\n", encoding="utf-8")
    git(repo, "add", "--", globbed, env=sb.env)
    git(repo, "commit", "-q", "-m", "glob path", env=sb.env)
    c_glob = git(repo, "rev-parse", "HEAD", env=sb.env).strip()
    sb.init_repo(repo)

    sb.run(repo, "register", "--bead", "bead-a", c_literal, check=True)
    sb.run(repo, "register", "--bead", "bead-b", c_glob, check=True)
    malicious = "\x1b[31mEVIL\x1b[0m $(touch PWNED) \u202e " + ("A" * 6000)
    sb.run(
        repo,
        "add",
        "--bead",
        "bead-a",
        "--kind",
        "decision",
        "--key",
        "hostile",
        c_literal,
        "--text",
        malicious,
        check=True,
    )
    # Oversized text is rejected before writing.
    too_big = sb.run(
        repo,
        "add",
        "--bead",
        "bead-a",
        "--kind",
        "decision",
        "--key",
        "big",
        c_literal,
        "--text",
        "B" * 9000,
    )
    assert too_big.returncode == 2

    # Literal pathspec: only c_literal, not the glob-equivalent path commit.
    ctx = sb.json(
        repo, "context", "--limit", "10", "--max-bytes", "8192", "--json", "--", literal
    )
    assert {r["commit"] for r in ctx["records"]} == {c_literal}
    assert c_glob not in {r["commit"] for r in ctx["records"]}
    assert {r["bead"] for r in ctx["records"]} == {"bead-a"}

    # Budget is enforced for JSON and human output.
    for budget in (256, 512, 1024):
        res = sb.run(
            repo,
            "context",
            "--limit",
            "50",
            "--max-bytes",
            str(budget),
            "--json",
            "--",
            literal,
        )
        assert res.returncode == 0, res.stderr
        assert len(res.stdout.encode("utf-8")) <= budget
        parsed = json.loads(res.stdout)
        assert parsed["truncated"] is True
        assert "\x1b" not in res.stdout
        res_h = sb.run(
            repo, "context", "--limit", "50", "--max-bytes", str(budget), "--", literal
        )
        assert res_h.returncode == 0, res_h.stderr
        assert len(res_h.stdout.encode("utf-8")) <= budget
        assert "\x1b" not in res_h.stdout
        assert not (repo / "PWNED").exists() and not (sb.root / "PWNED").exists()

    too_small = sb.run(repo, "context", "--max-bytes", "64", "--", literal)
    assert too_small.returncode == 2
    no_path = sb.run(repo, "context")
    assert no_path.returncode == 2


# --- reconcile and automation ----------------------------------------------


def test_reconcile_closure_lifecycle_idempotent_and_store_failures(sb: Sandbox) -> None:
    repo, (c1, c2) = sb.repo()
    sb.write_beads([open_bead("demo-1")])
    sb.init_repo(repo)
    sb.run(repo, "register", "--bead", "demo-1", c1, c2, check=True)
    ev_tip = ref_tip(repo, "refs/notes/gascity-events")
    sum_tip = ref_tip(repo, "refs/notes/gascity")

    dry = sb.json(repo, "reconcile", "--dry-run")
    assert dry["dry_run"] is True
    assert dry["examined"] == 2 and dry["added"] == 0 and dry["unchanged"] == 2
    assert ref_tip(repo, "refs/notes/gascity-events") == ev_tip

    sb.write_beads(
        [
            {
                **open_bead("demo-1"),
                "status": "closed",
                "closed_at": "2026-12-28T12:00:00Z",
            }
        ]
    )
    applied = sb.json(repo, "reconcile")
    assert applied["examined"] == 2 and applied["added"] == 2 and applied["failed"] == 0
    closures = [e for e in all_events(repo) if e["kind"] == "closure"]
    assert len(closures) == 2
    assert all(e["key"] == "closed:2026-12-28T12:00:00Z" for e in closures)
    assert all(e["closed_at"] == "2026-12-28T12:00:00Z" for e in closures)

    ev_tip = ref_tip(repo, "refs/notes/gascity-events")
    sum_tip = ref_tip(repo, "refs/notes/gascity")
    repeat = sb.json(repo, "reconcile")
    assert repeat["added"] == 0 and repeat["unchanged"] == 2
    assert ref_tip(repo, "refs/notes/gascity-events") == ev_tip
    assert ref_tip(repo, "refs/notes/gascity") == sum_tip

    # Reopen preserves prior closure observations.
    sb.write_beads([{**open_bead("demo-1"), "status": "open", "closed_at": None}])
    reopened = sb.json(repo, "reconcile")
    assert reopened["added"] == 0
    assert len([e for e in all_events(repo) if e["kind"] == "closure"]) == 2

    # A new close transition gets a distinct durable key.
    sb.write_beads(
        [
            {
                **open_bead("demo-1"),
                "status": "closed",
                "closed_at": "2026-12-29T09:30:00Z",
            }
        ]
    )
    reclosed = sb.json(repo, "reconcile")
    assert reclosed["added"] == 2
    keys = {e["key"] for e in all_events(repo) if e["kind"] == "closure"}
    assert keys == {
        "closed:2026-12-28T12:00:00Z",
        "closed:2026-12-29T09:30:00Z",
    }

    # Missing beads are unresolved diagnostics, not command failures.
    sb.write_beads([open_bead("demo-2")])
    sb.run(repo, "register", "--bead", "demo-2", c1, check=True)
    ev_tip = ref_tip(repo, "refs/notes/gascity-events")
    sb.write_beads([])
    missing = sb.run(repo, "reconcile", "--bead", "demo-2", "--json")
    assert missing.returncode == 0, missing.stderr
    payload = json.loads(missing.stdout)
    assert payload["unresolved"] == 1 and payload["failed"] == 0
    assert "unresolved bead" in missing.stderr
    assert ref_tip(repo, "refs/notes/gascity-events") == ev_tip

    # Unavailable store is a failure with a diagnostic, preserving good data.
    unavailable = sb.run(
        repo,
        "reconcile",
        "--json",
        env={"FAKE_BEADS_JSON": str(sb.root / "missing-beads.json")},
    )
    assert unavailable.returncode == 1
    assert "unavailable" in unavailable.stderr.lower()
    assert ref_tip(repo, "refs/notes/gascity-events") == ev_tip


def test_reconcile_bounded_fair_passes_and_cursor_loss(sb: Sandbox) -> None:
    files = {f"f{i}.txt": f"file {i}\n" for i in range(4)}
    repo, commits = sb.repo(files=files)
    beads_commits = commits[:4]
    sb.write_beads(
        [
            {
                **open_bead("demo-many"),
                "status": "closed",
                "closed_at": "2026-12-28T01:02:03Z",
            }
        ]
    )
    sb.init_repo(repo)
    sb.run(repo, "register", "--bead", "demo-many", *beads_commits, check=True)

    total_added = 0
    for _ in range(2):
        payload = sb.json(repo, "reconcile", "--limit", "2")
        assert payload["examined"] == 2
        total_added += payload["added"]
    assert total_added == 4
    assert len([e for e in all_events(repo) if e["kind"] == "closure"]) == 4

    common = Path(
        git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    )
    cursor = common / "gascity-notes" / "reconcile-cursor.json"
    # A bounded pass keeps a disposable cursor for fair rotation.
    assert cursor.exists()
    tip = ref_tip(repo, "refs/notes/gascity-events")
    third = sb.json(repo, "reconcile", "--limit", "2")
    assert third["examined"] == 2 and third["added"] == 0 and third["unchanged"] == 2
    assert ref_tip(repo, "refs/notes/gascity-events") == tip
    # A pass that covers all pairs clears the cursor.
    full = sb.json(repo, "reconcile", "--limit", "10")
    assert full["examined"] == 4 and full["added"] == 0 and full["unchanged"] == 4
    assert not cursor.exists()
    # Losing the cursor and running a full pass is still idempotent.
    cursor.write_text('{"v":1,"after":"bogus"}', encoding="utf-8")
    full2 = sb.json(repo, "reconcile", "--limit", "0")
    assert full2["examined"] == 4 and full2["added"] == 0 and full2["unchanged"] == 4
    assert ref_tip(repo, "refs/notes/gascity-events") == tip
    assert not cursor.exists()


def test_rewrites_keep_original_evidence_and_successors_are_explicit(
    sb: Sandbox,
) -> None:
    repo, (c1, c2) = sb.repo()
    sb.write_beads([open_bead("demo-1")])
    sb.init_repo(repo)
    sb.run(repo, "register", "--bead", "demo-1", c1, check=True)
    review = sb.json(
        repo,
        "add",
        "--bead",
        "demo-1",
        "--kind",
        "review",
        "--key",
        "review-1",
        c1,
        "--text",
        "Reviewed against the original object.",
    )
    verify = sb.json(
        repo,
        "add",
        "--bead",
        "demo-1",
        "--kind",
        "verification",
        "--key",
        "verify-1",
        "--check",
        "unit",
        "--result",
        "pass",
        "--run",
        "run-123",
        c1,
        "--text",
        "Unit tests pass on this tree.",
    )
    assert verify["event"]["result"] == "pass"

    # Rewrite the first commit (amend) and create a successor object.
    (repo / "a.txt").write_text("one amended\n", encoding="utf-8")
    git(repo, "add", "a.txt", env=sb.env)
    git(repo, "commit", "--amend", "-q", "-m", "add a.txt (amended)", env=sb.env)
    c1_new = git(repo, "rev-parse", "HEAD", env=sb.env).strip()
    assert c1_new != c1

    # Original evidence stays tied to the original commit object.
    old_show = sb.json(repo, "show", c1)
    assert {r["kind"] for r in old_show["records"]} == {
        "registration",
        "review",
        "verification",
    }
    # The rewritten commit inherits nothing, even though its tree is close.
    new_show = sb.json(repo, "show", c1_new)
    assert new_show["records"] == []

    # Explicit successor registration with a lineage reference.
    reg_id = next(r["id"] for r in old_show["records"] if r["kind"] == "registration")
    successor = sb.json(
        repo, "register", "--bead", "demo-1", "--supersedes", reg_id, c1_new
    )
    assert successor["events"][0]["supersedes"] == reg_id
    new_show = sb.json(repo, "show", c1_new)
    assert {r["kind"] for r in new_show["records"]} == {"registration"}
    assert all(r["commit"] == c1_new for r in new_show["records"])
    # Verification still lives on the original object only.
    assert review["event"]["commit"] == c1 and verify["event"]["commit"] == c1


def test_private_scope_excluded_from_summary_and_default_context(sb: Sandbox) -> None:
    repo, (c1, _) = sb.repo()
    sb.write_beads([open_bead("demo-1")])
    sb.init_repo(repo)
    sb.run(repo, "register", "--bead", "demo-1", c1, check=True)
    sb.run(
        repo,
        "add",
        "--bead",
        "demo-1",
        "--kind",
        "decision",
        "--key",
        "public-note",
        c1,
        "--text",
        "Public decision.",
        check=True,
    )
    priv = sb.json(
        repo,
        "add",
        "--bead",
        "demo-1",
        "--kind",
        "observation",
        "--key",
        "secret-note",
        "--scope",
        "private",
        c1,
        "--text",
        "LOCAL-ONLY-TEXT",
    )
    assert priv["event"]["scope"] == "private"

    show = sb.json(repo, "show", c1)
    scopes = {r["key"]: r["scope"] for r in show["records"]}
    assert scopes["secret-note"] == "private"
    assert "LOCAL-ONLY-TEXT" not in (show["summary"] or "")
    assert "LOCAL-ONLY-TEXT" in note_text(repo, "refs/notes/gascity-private", c1)
    assert "LOCAL-ONLY-TEXT" not in note_text(repo, "refs/notes/gascity", c1)

    default_ctx = sb.json(repo, "context", "--", "a.txt")
    assert {r["key"] for r in default_ctx["records"]} == {"registration", "public-note"}
    assert all(r["scope"] == "public" for r in default_ctx["records"])
    private_ctx = sb.json(repo, "context", "--include-private", "--", "a.txt")
    assert "secret-note" in [r["key"] for r in private_ctx["records"]]

    bead = sb.json(repo, "bead", "demo-1")
    assert "secret-note" in [r["key"] for r in bead["records"]]


# --- parallel writers, linked worktrees and multi-rig isolation ------------


def test_parallel_linked_worktrees_retain_all_events(sb: Sandbox) -> None:
    city = sb.root / "city"
    city.mkdir()
    main_repo, (target, _) = sb.repo(name="shared")
    rigs = {
        "rigs": [
            {
                "name": "shared",
                "path": str(main_repo),
                "prefix": "sh",
                "hq": False,
                "suspended": False,
                "beads": "initialized",
            }
        ]
    }
    rigs_path = sb.root / "rigs.json"
    rigs_path.write_text(json.dumps(rigs), encoding="utf-8")
    beads_dir = sb.root / "rigbeads"
    beads_dir.mkdir()
    sb.write_beads([open_bead("sh-1"), open_bead("sh-2")], beads_dir / "shared.json")
    env = {
        "GC_CITY_PATH": str(city),
        "FAKE_RIGS_JSON": str(rigs_path),
        "FAKE_BEADS_DIR": str(beads_dir),
    }
    sb.init_repo(main_repo, project="shared", store="shared", env=env)

    wt1 = sb.root / "wt1"
    wt2 = sb.root / "wt2"
    git(main_repo, "worktree", "add", "-q", "-b", "b1", str(wt1), env=sb.env)
    git(main_repo, "worktree", "add", "-q", "-b", "b2", str(wt2), env=sb.env)
    for wt, name in ((wt1, "w1.txt"), (wt2, "w2.txt")):
        (wt / name).write_text(f"{name}\n", encoding="utf-8")
        git(wt, "add", name, env=sb.env)
        git(wt, "commit", "-q", "-m", f"add {name}", env=sb.env)

    # Resolve each worktree's HEAD before switching directories; register the
    # shared target commit for both beads first.
    sb.run(main_repo, "register", "--bead", "sh-1", target, env=env, check=True)
    sb.run(main_repo, "register", "--bead", "sh-2", target, env=env, check=True)

    def spawn(args: list[str], cwd: Path) -> subprocess.Popen[str]:
        run_env = {**sb.env, **env}
        return subprocess.Popen(
            [str(SCRIPT), *args],
            cwd=str(cwd),
            env=run_env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    procs: list[subprocess.Popen[str]] = []
    for i in range(3):
        procs.append(
            spawn(
                [
                    "add",
                    "--bead",
                    "sh-1",
                    "--kind",
                    "decision",
                    "--key",
                    f"w1-{i}",
                    target,
                    "--text",
                    f"worktree one note {i}",
                ],
                wt1,
            )
        )
        procs.append(
            spawn(
                [
                    "add",
                    "--bead",
                    "sh-2",
                    "--kind",
                    "decision",
                    "--key",
                    f"w2-{i}",
                    target,
                    "--text",
                    f"worktree two note {i}",
                ],
                wt2,
            )
        )
    # Register a distinct commit per worktree concurrently as well.
    head1 = git(wt1, "rev-parse", "HEAD", env=sb.env).strip()
    head2 = git(wt2, "rev-parse", "HEAD", env=sb.env).strip()
    procs.append(spawn(["register", "--bead", "sh-1", "HEAD"], wt1))
    procs.append(spawn(["register", "--bead", "sh-2", "HEAD"], wt2))
    for proc in procs:
        out, err = proc.communicate(timeout=120)
        assert proc.returncode == 0, f"parallel command failed: {err or out}"

    events = all_events(main_repo)
    ids = {e["id"] for e in events}
    assert len(ids) == len(events)  # no duplicates
    keys = {e["key"] for e in events if e["kind"] == "decision"}
    assert keys == {f"w1-{i}" for i in range(3)} | {f"w2-{i}" for i in range(3)}
    assert any(e["commit"] == head1 for e in events)
    assert any(e["commit"] == head2 for e in events)
    # The shared target note retains every event from both worktrees.
    target_note = note_text(main_repo, "refs/notes/gascity-events", target)
    lines = [json.loads(x) for x in target_note.splitlines()]
    assert len([e for e in lines if e["kind"] == "decision"]) == 6


def test_multi_rig_ambiguity_mismatch_and_no_cross_store_leak(sb: Sandbox) -> None:
    city = sb.root / "city"
    city.mkdir()
    repo_a, (ca, _) = sb.repo(name="repo-a")
    repo_b, (cb, _) = sb.repo(name="repo-b")
    rigs = {
        "rigs": [
            {
                "name": "rig-a",
                "path": str(repo_a),
                "prefix": "aa",
                "hq": False,
                "suspended": False,
                "beads": "initialized",
            },
            {
                "name": "rig-b",
                "path": str(repo_b),
                "prefix": "bb",
                "hq": False,
                "suspended": False,
                "beads": "initialized",
            },
        ]
    }
    rigs_path = sb.root / "rigs.json"
    rigs_path.write_text(json.dumps(rigs), encoding="utf-8")
    beads_dir = sb.root / "rigbeads"
    beads_dir.mkdir()
    # Same bead ID present in both stores.
    same_id = "same-1"
    sb.write_beads(
        [
            {
                **open_bead(same_id),
                "status": "closed",
                "closed_at": "2026-12-28T01:00:00Z",
            }
        ],
        beads_dir / "rig-a.json",
    )
    sb.write_beads(
        [
            {
                **open_bead(same_id),
                "status": "closed",
                "closed_at": "2026-12-28T02:00:00Z",
            }
        ],
        beads_dir / "rig-b.json",
    )
    env = {
        "GC_CITY_PATH": str(city),
        "FAKE_RIGS_JSON": str(rigs_path),
        "FAKE_BEADS_DIR": str(beads_dir),
    }
    sb.init_repo(repo_a, project="proj-a", store="store-a", env=env)
    sb.init_repo(repo_b, project="proj-b", store="store-b", env=env)
    sb.run(repo_a, "register", "--bead", same_id, ca, env=env, check=True)
    sb.run(repo_b, "register", "--bead", same_id, cb, env=env, check=True)

    # Same bead ID in two stores must never cross rigs.
    result = sb.json(city, "reconcile", env={**env, "GC_CITY_PATH": str(city)})
    assert result["examined"] == 2 and result["added"] == 2
    assert all(
        e["project"] == "proj-a" and e["store"] == "store-a" for e in all_events(repo_a)
    )
    assert all(
        e["project"] == "proj-b" and e["store"] == "store-b" for e in all_events(repo_b)
    )
    assert all(e["commit"] == ca for e in all_events(repo_a))
    assert all(e["commit"] == cb for e in all_events(repo_b))
    assert [e["key"] for e in all_events(repo_a) if e["kind"] == "closure"] == [
        "closed:2026-12-28T01:00:00Z"
    ]
    assert [e["key"] for e in all_events(repo_b) if e["kind"] == "closure"] == [
        "closed:2026-12-28T02:00:00Z"
    ]

    # Ambiguous --bead without --rig fails without writes.
    tips_a = ref_tip(repo_a, "refs/notes/gascity-events")
    tips_b = ref_tip(repo_b, "refs/notes/gascity-events")
    ambiguous = sb.run(city, "reconcile", "--bead", "same-1", env=env)
    assert ambiguous.returncode == 2
    assert "ambiguous" in ambiguous.stderr.lower()
    assert ref_tip(repo_a, "refs/notes/gascity-events") == tips_a
    assert ref_tip(repo_b, "refs/notes/gascity-events") == tips_b

    # Wrong rig selection from inside another repository is rejected.
    mismatch = sb.run(
        repo_a, "register", "--bead", "aa-1", ca, "--rig", "rig-b", env=env
    )
    assert mismatch.returncode == 2
    assert "mismatched" in mismatch.stderr.lower()
    assert ref_tip(repo_a, "refs/notes/gascity-events") == tips_a

    # Imported/mismatched project identity is reported as unresolved mapping,
    # not applied against local Beads.
    sb.write_beads(
        [
            {
                **open_bead("bb-2"),
                "status": "closed",
                "closed_at": "2026-12-28T03:00:00Z",
            }
        ],
        beads_dir / "rig-b.json",
    )
    sb.run(repo_b, "register", "--bead", "bb-2", cb, env=env, check=True)
    # Rewrite rig-b's identity so existing events (proj-b/store-b) no longer match.
    sb.run(
        repo_b,
        "init",
        "--force",
        "--project",
        "other",
        "--store",
        "other",
        env=env,
        check=True,
    )
    tip_b = ref_tip(repo_b, "refs/notes/gascity-events")
    unresolved = sb.run(repo_b, "reconcile", "--json", env=env)
    assert unresolved.returncode == 0
    data = json.loads(unresolved.stdout)
    assert data["unresolved"] >= 1 and data["added"] == 0
    assert "unresolved mapping" in unresolved.stderr
    assert ref_tip(repo_b, "refs/notes/gascity-events") == tip_b


def test_placeholder_rig_path_uses_the_sessions_checkout(sb: Sandbox) -> None:
    """In a pod the rig path is an empty placeholder and GC_DIR is the checkout."""
    city = sb.root / "city"
    placeholder = city / "external-rigs" / "team"
    checkout = city / "pods" / "team"
    unrelated = sb.root / "unrelated"
    placeholder.mkdir(parents=True)
    for repo in (checkout, unrelated):
        repo.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(repo)], env=sb.env, check=True)
    rigs = sb.root / "rigs.json"
    rigs.write_text(
        json.dumps(
            {"rigs": [{"name": "team", "path": str(placeholder), "prefix": "tm"}]}
        ),
        encoding="utf-8",
    )
    env = {
        **sb.env,
        "FAKE_RIGS_JSON": str(rigs),
        "GC_CITY_PATH": str(city),
        "GC_RIG": "team",
        "GC_DIR": str(checkout),
    }

    def init(cwd: Path, **extra: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [str(SCRIPT), "init", "--project", "team", "--store", "team-store"],
            cwd=cwd,
            env={**env, **extra},
            text=True,
            capture_output=True,
        )

    # From the city root, as an order or a fresh shell would run it.
    result = init(city)
    assert result.returncode == 0, result.stderr
    assert (checkout / ".git" / "gascity-notes" / "config.json").is_file()

    # Another repository must still not be taken for the rig.
    result = init(unrelated)
    assert result.returncode == 2
    assert "mismatched repository and rig" in result.stderr
    assert not (unrelated / ".git" / "gascity-notes").exists()

    # Nor may the session's checkout stand in for a rig that is not its own.
    result = init(city, GC_RIG="other")
    assert result.returncode == 2


def test_parallel_worktrees_serialization_cas_under_contention(sb: Sandbox) -> None:
    repo, (c1, _) = sb.repo()
    sb.write_beads([open_bead("demo-1")])
    sb.init_repo(repo)
    sb.run(repo, "register", "--bead", "demo-1", c1, check=True)

    env = dict(sb.env)
    procs = [
        subprocess.Popen(
            [
                str(SCRIPT),
                "add",
                "--bead",
                "demo-1",
                "--kind",
                "decision",
                "--key",
                f"burst-{i}",
                c1,
                "--text",
                f"burst note {i}",
            ],
            cwd=str(repo),
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        for i in range(8)
    ]
    for proc in procs:
        out, err = proc.communicate(timeout=120)
        assert proc.returncode == 0, f"contended writer failed: {err or out}"
    events = all_events(repo)
    keys = {e["key"] for e in events if e["kind"] == "decision"}
    assert keys == {f"burst-{i}" for i in range(8)}


# --- backfill and doctor/rebuild -------------------------------------------


def test_backfill_imports_only_explicit_metadata_and_is_idempotent(sb: Sandbox) -> None:
    repo, (c1, c2) = sb.repo()
    git(repo, "checkout", "-q", "-b", "other", env=sb.env)
    (repo / "c.txt").write_text("three\n", encoding="utf-8")
    git(repo, "add", "c.txt", env=sb.env)
    git(repo, "commit", "-q", "-m", "unrelated", env=sb.env)
    c3 = git(repo, "rev-parse", "HEAD", env=sb.env).strip()
    git(repo, "checkout", "-q", "main", env=sb.env)
    (repo / "d.txt").write_text("four\n", encoding="utf-8")
    git(repo, "add", "d.txt", env=sb.env)
    git(repo, "commit", "-q", "-m", "open work", env=sb.env)
    c4 = git(repo, "rev-parse", "HEAD", env=sb.env).strip()

    closed = closed_bead("kydos-i2e2", [c1, c2])
    closed["title"] = "SECRET TITLE"
    closed["description"] = "SECRET DESCRIPTION"
    open_work = open_bead("kydos-open1", c4)
    open_work["description"] = "SECRET OPEN DESCRIPTION"
    missing_commit = open_bead("kydos-miss")
    missing_commit["metadata"] = {"gc.work_commit": "deadbeef" * 5}
    sb.write_beads([closed, open_work, missing_commit])
    sb.init_repo(repo)

    dry = sb.json(repo, "backfill", "--dry-run")
    assert dry["dry_run"] is True
    assert dry["beads_scanned"] == 3
    assert dry["unresolved"] == 1
    # closed bead: 2 commits (registrations + closures) = 4; open bead: 1 registration.
    assert dry["added"] == 5 and dry["failed"] == 0
    assert ref_tip(repo, "refs/notes/gascity-events") == ""

    applied = sb.json(repo, "backfill", "--apply")
    assert (
        applied["added"] == 5 and applied["unresolved"] == 1 and applied["failed"] == 0
    )
    events = all_events(repo)
    assert {e["commit"] for e in events} == {c1, c2, c4}
    assert c3 not in {e["commit"] for e in events}
    assert all("SECRET" not in e["text"] for e in events)
    assert len([e for e in events if e["kind"] == "closure"]) == 2
    assert {e["key"] for e in events if e["kind"] == "closure"} == {
        "closed:2026-12-27T06:05:15Z"
    }

    ev_tip = ref_tip(repo, "refs/notes/gascity-events")
    sum_tip = ref_tip(repo, "refs/notes/gascity")
    again = sb.json(repo, "backfill", "--apply")
    assert again["added"] == 0 and again["unchanged"] == 5
    assert ref_tip(repo, "refs/notes/gascity-events") == ev_tip
    assert ref_tip(repo, "refs/notes/gascity") == sum_tip


def test_doctor_and_rebuild_repair_stale_or_interrupted_state(sb: Sandbox) -> None:
    repo, (c1, c2) = sb.repo()
    sb.write_beads(
        [
            {
                **open_bead("demo-1"),
                "status": "closed",
                "closed_at": "2026-12-28T01:00:00Z",
            }
        ]
    )
    sb.init_repo(repo)
    sb.run(repo, "register", "--bead", "demo-1", c1, check=True)
    sb.run(
        repo,
        "add",
        "--bead",
        "demo-1",
        "--kind",
        "decision",
        "--key",
        "k1",
        c1,
        "--text",
        "hello",
        check=True,
    )
    sb.run(repo, "reconcile", check=True)

    clean = sb.run(repo, "doctor", "--json")
    assert clean.returncode == 0, clean.stderr
    assert json.loads(clean.stdout)["ok"] is True

    good_summary = note_text(repo, "refs/notes/gascity", c1)
    events_tip = ref_tip(repo, "refs/notes/gascity-events")
    summary_tip = ref_tip(repo, "refs/notes/gascity")

    # Interrupted-summary recovery: delete summaries, preview, then apply.
    git(repo, "update-ref", "-d", "refs/notes/gascity", env=sb.env)
    doctor = sb.run(repo, "doctor", "--json")
    assert doctor.returncode == 1
    findings = json.loads(doctor.stdout)["findings"]
    assert any(f["check"] == "summaries" for f in findings)
    assert ref_tip(repo, "refs/notes/gascity") == ""

    preview = sb.json(repo, "rebuild", "--dry-run")
    assert preview["dry_run"] is True and preview["changed"] is True
    assert ref_tip(repo, "refs/notes/gascity") == ""
    assert ref_tip(repo, "refs/notes/gascity-events") == events_tip

    rebuilt = sb.json(repo, "rebuild", "--apply")
    assert rebuilt["changed"] is True and rebuilt["invalid"] == 0
    assert note_text(repo, "refs/notes/gascity", c1) == good_summary
    assert ref_tip(repo, "refs/notes/gascity-events") == events_tip
    assert sb.run(repo, "doctor").returncode == 0

    # Repeated rebuild is a no-op and does not grow history.
    tip = ref_tip(repo, "refs/notes/gascity")
    again = sb.json(repo, "rebuild", "--apply")
    assert again["changed"] is False
    assert ref_tip(repo, "refs/notes/gascity") == tip

    # Stale summary content is detected and repaired.
    git(
        repo,
        "notes",
        "--ref=refs/notes/gascity",
        "add",
        "-f",
        "-m",
        "stale",
        c1,
        env=sb.env,
    )
    stale_tip = ref_tip(repo, "refs/notes/gascity")
    assert sb.run(repo, "doctor").returncode == 1
    sb.json(repo, "rebuild", "--apply")
    assert note_text(repo, "refs/notes/gascity", c1) == good_summary
    assert ref_tip(repo, "refs/notes/gascity") != stale_tip

    # Invalid records are preserved, reported and excluded from summaries.
    bad_note = note_text(repo, "refs/notes/gascity-events", c1)
    git(
        repo,
        "notes",
        "--ref=refs/notes/gascity-events",
        "add",
        "-f",
        "-m",
        bad_note + "\nnot-json",
        c1,
        env=sb.env,
    )
    invalid_tip = ref_tip(repo, "refs/notes/gascity-events")
    bad = sb.run(repo, "rebuild", "--apply", "--json")
    assert bad.returncode == 1
    payload = json.loads(bad.stdout)
    assert payload["invalid"] == 1
    assert ref_tip(repo, "refs/notes/gascity-events") == invalid_tip  # events untouched
    assert "not-json" in note_text(repo, "refs/notes/gascity-events", c1)
    doc = sb.run(repo, "doctor", "--json")
    assert doc.returncode == 1
    assert any(f["check"] == "records" for f in json.loads(doc.stdout)["findings"])


def test_doctor_reports_invalid_records_and_preserves_state(sb: Sandbox) -> None:
    repo, (c1, _) = sb.repo()
    sb.write_beads([open_bead("demo-1")])
    sb.init_repo(repo)
    sb.run(repo, "register", "--bead", "demo-1", c1, check=True)
    before = snapshot_git_state(repo, sb.env)
    # Inject a duplicate/conflicting ID and bad scope into the shareable ref.
    line = next(
        l
        for l in note_text(repo, "refs/notes/gascity-events", c1).splitlines()
        if l.strip()
    )
    bad_event = json.loads(line)
    bad_event["scope"] = "private"
    git(
        repo,
        "notes",
        "--ref=refs/notes/gascity-events",
        "add",
        "-f",
        "-m",
        line + "\n" + json.dumps(bad_event),
        c1,
        env=sb.env,
    )
    after_write = snapshot_git_state(repo, sb.env)
    result = sb.run(repo, "doctor", "--json")
    assert result.returncode == 1
    findings = json.loads(result.stdout)["findings"]
    checks = {f["check"] for f in findings}
    assert "records" in checks
    after_doctor = snapshot_git_state(repo, sb.env)
    assert after_doctor["head"] == after_write["head"]
    assert after_doctor["notes"] == after_write["notes"]
    assert after_doctor["status"] == before["status"]


# --- sync ------------------------------------------------------------------


def _make_remote_and_clones(
    sb: Sandbox, count: int = 2, tag: str = "main"
) -> tuple[Path, list[Path]]:
    origin = sb.root / f"origin-{tag}.git"
    origin.mkdir()
    git(origin, "init", "--bare", "-q", "-b", "main", env=sb.env)
    seed, (commit, _) = sb.repo(name=f"seed-{tag}")
    git(seed, "remote", "add", "origin", str(origin), env=sb.env)
    git(seed, "push", "-q", "origin", "main", env=sb.env)
    clones = []
    for i in range(count):
        clone = sb.root / f"clone-{tag}-{i}"
        git(sb.root, "clone", "-q", str(origin), str(clone), env=sb.env)
        clones.append(clone)
    return origin, clones


def test_sync_two_clones_converge_and_never_publish_private_or_summary(
    sb: Sandbox,
) -> None:
    origin, (a, b) = _make_remote_and_clones(sb, 2)
    commit = git(a, "rev-parse", "HEAD", env=sb.env).strip()
    sb.write_beads([open_bead("bead-a"), open_bead("bead-b")])
    for clone in (a, b):
        sb.init_repo(clone, project="demo", store="demo-store", remote="origin")
    # Independent annotations of the same commit in each clone.
    sb.run(a, "register", "--bead", "bead-a", commit, check=True)
    sb.run(
        a,
        "add",
        "--bead",
        "bead-a",
        "--kind",
        "decision",
        "--key",
        "a-choice",
        commit,
        "--text",
        "A decision.",
        check=True,
    )
    sb.run(
        a,
        "add",
        "--bead",
        "bead-a",
        "--kind",
        "observation",
        "--key",
        "a-secret",
        "--scope",
        "private",
        commit,
        "--text",
        "PRIVATE-A",
        check=True,
    )
    sb.run(b, "register", "--bead", "bead-b", commit, check=True)
    sb.run(
        b,
        "add",
        "--bead",
        "bead-b",
        "--kind",
        "decision",
        "--key",
        "b-choice",
        commit,
        "--text",
        "B decision.",
        check=True,
    )

    # Dry-run never updates durable refs or pushes.
    a_local_tip = ref_tip(a, "refs/notes/gascity-events")
    preview = sb.json(a, "sync", "--remote", "origin", "--dry-run")
    assert preview["dry_run"] is True and preview["would_push"] is True
    assert ref_tip(a, "refs/notes/gascity-events") == a_local_tip
    assert git(origin, "for-each-ref", "refs/notes", env=sb.env).strip() == ""

    # First publication from A.
    pushed_a = sb.json(a, "sync", "--remote", "origin", "--apply")
    assert pushed_a["pushed"] is True
    remote_events = events_for(origin, "refs/notes/gascity-events")
    remote_ids = {e["id"] for evs in remote_events.values() for e in evs}
    assert any(e["key"] == "a-choice" for evs in remote_events.values() for e in evs)
    assert b"PRIVATE-A" not in git_bytes(
        origin, "notes", "--ref=refs/notes/gascity-events", "show", commit
    )
    refs_now = git(
        origin, "for-each-ref", "--format=%(refname)", "refs/notes", env=sb.env
    ).split()
    assert refs_now == ["refs/notes/gascity-events"]

    # B merges divergent local and remote note histories, retaining both parents.
    merged_b = sb.json(b, "sync", "--remote", "origin", "--apply")
    assert merged_b["local_changed"] is True and merged_b["pushed"] is True
    b_commit = ref_tip(b, "refs/notes/gascity-events")
    parents = git(b, "rev-list", "--parents", "-n", "1", b_commit, env=sb.env).split()
    assert len(parents) == 3  # commit + two parents
    b_events = all_events(b)
    assert {e["key"] for e in b_events} == {"registration", "a-choice", "b-choice"}
    assert len(b_events) == 4
    # A's private record never enters the shareable events ref.
    assert all(e["scope"] == "public" for e in b_events)

    # A catches up and both clones converge on the same events ref tip.
    caught = sb.json(a, "sync", "--remote", "origin", "--apply")
    assert caught["pushed"] is False
    assert ref_tip(a, "refs/notes/gascity-events") == ref_tip(
        b, "refs/notes/gascity-events"
    )
    a_events = all_events(a)
    assert {e["id"] for e in a_events} == {e["id"] for e in b_events}
    assert "PRIVATE-A" in note_text(a, "refs/notes/gascity-private", commit)
    # Remote still has zero private content, and no summary/private refs.
    remote_refs = git(
        origin, "for-each-ref", "--format=%(refname)", "refs/notes", env=sb.env
    ).split()
    assert remote_refs == ["refs/notes/gascity-events"]
    assert b"PRIVATE-A" not in git_bytes(
        origin, "notes", "--ref=refs/notes/gascity-events", "show", commit
    )


def git_bytes(repo: Path, *args: str) -> bytes:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        check=False,
    ).stdout


def test_sync_conflict_invalid_remote_missing_object_and_denied_push(
    sb: Sandbox,
) -> None:
    origin, (a, b) = _make_remote_and_clones(sb, 2)
    commit = git(a, "rev-parse", "HEAD", env=sb.env).strip()
    sb.write_beads([open_bead("bead-x")])
    for clone in (a, b):
        sb.init_repo(clone, project="demo", store="demo-store", remote="origin")
        sb.run(clone, "register", "--bead", "bead-x", commit, check=True)
        sb.run(
            clone,
            "add",
            "--bead",
            "bead-x",
            "--kind",
            "decision",
            "--key",
            "same-key",
            commit,
            "--text",
            "text from A" if clone == a else "text from B",
            check=True,
        )
    sb.json(a, "sync", "--remote", "origin", "--apply")
    # Same-ID conflict: B refuses, preserves local data and a conflict record.
    b_tip = ref_tip(b, "refs/notes/gascity-events")
    conflict = sb.run(b, "sync", "--remote", "origin", "--apply")
    assert conflict.returncode == 1
    assert "conflict" in conflict.stderr.lower()
    assert ref_tip(b, "refs/notes/gascity-events") == b_tip
    assert "text from B" in note_text(b, "refs/notes/gascity-events", commit)
    assert "text from A" not in note_text(b, "refs/notes/gascity-events", commit)
    common_b = Path(
        git(b, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    )
    assert list((common_b / "gascity-notes" / "conflicts").glob("evt-*.json"))

    # Invalid remote record: rejected without replacing good local data.
    origin_bad, (ia, ib) = _make_remote_and_clones(sb, 2, tag="bad")
    commit_bad = git(ia, "rev-parse", "HEAD", env=sb.env).strip()
    for clone in (ia, ib):
        sb.init_repo(clone, project="demo", store="demo-store", remote="origin")
    sb.run(ia, "register", "--bead", "bead-x", commit_bad, check=True)
    sb.run(ib, "register", "--bead", "bead-x", commit_bad, check=True)
    ib_tip = ref_tip(ib, "refs/notes/gascity-events")
    # Publish a valid event, then a malformed line on an additional commit.
    sb.json(ia, "sync", "--remote", "origin", "--apply")
    (ia / "bad.txt").write_text("bad\n", encoding="utf-8")
    git(ia, "add", "bad.txt", env=sb.env)
    git(ia, "commit", "-q", "-m", "bad commit", env=sb.env)
    bad_commit = git(ia, "rev-parse", "HEAD", env=sb.env).strip()
    git(
        ia,
        "notes",
        "--ref=refs/notes/gascity-events",
        "add",
        "-m",
        "not-json",
        bad_commit,
        env=sb.env,
    )
    git(ia, "push", "-q", "origin", "refs/notes/gascity-events", env=sb.env)
    invalid = sb.run(ib, "sync", "--remote", "origin", "--apply")
    assert invalid.returncode == 1
    assert (
        "invalid" in invalid.stderr.lower()
        or "not available locally" in invalid.stderr.lower()
    )
    assert ref_tip(ib, "refs/notes/gascity-events") == ib_tip
    assert "bead-x" in note_text(ib, "refs/notes/gascity-events", commit_bad)
    origin2, (d, e) = _make_remote_and_clones(sb, 2, tag="missing")
    commit_d = git(d, "rev-parse", "HEAD", env=sb.env).strip()
    for clone in (d, e):
        sb.init_repo(clone, project="demo", store="demo-store", remote="origin")
    sb.run(d, "register", "--bead", "bead-x", commit_d, check=True)
    sb.json(d, "sync", "--remote", "origin", "--apply")
    # Create a commit in D that is not on origin/main, annotate it, publish notes.
    (d / "unpushed.txt").write_text("unpushed\n", encoding="utf-8")
    git(d, "add", "unpushed.txt", env=sb.env)
    git(d, "commit", "-q", "-m", "unpushed commit", env=sb.env)
    unpushed = git(d, "rev-parse", "HEAD", env=sb.env).strip()
    sb.run(d, "register", "--bead", "bead-x", unpushed, check=True)
    sb.json(d, "sync", "--remote", "origin", "--apply")
    e_tip = ref_tip(e, "refs/notes/gascity-events")
    missing = sb.run(e, "sync", "--remote", "origin", "--apply")
    assert missing.returncode == 1
    assert "not available locally" in missing.stderr
    assert ref_tip(e, "refs/notes/gascity-events") == e_tip

    # Denied push leaves local records usable and the remote untouched.
    origin3, (f,) = _make_remote_and_clones(sb, 1, tag="denied")
    commit_f = git(f, "rev-parse", "HEAD", env=sb.env).strip()
    sb.init_repo(f, project="demo", store="demo-store", remote="origin")
    sb.run(f, "register", "--bead", "bead-x", commit_f, check=True)
    hook = origin3 / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho denied >&2\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    denied = sb.run(f, "sync", "--remote", "origin", "--apply")
    assert denied.returncode == 1
    assert "denied" in denied.stderr.lower() or "failed" in denied.stderr.lower()
    assert "bead-x" in note_text(f, "refs/notes/gascity-events", commit_f)
    assert git(origin3, "for-each-ref", "refs/notes", env=sb.env).strip() == ""

    # Unreachable remote is an unavailable-dependency failure.
    shutil.rmtree(origin3)
    unreachable = sb.run(f, "sync", "--remote", "origin", "--apply")
    assert unreachable.returncode == 3
    assert "bead-x" in note_text(f, "refs/notes/gascity-events", commit_f)


def test_sync_requires_config_and_remote_allowlist(sb: Sandbox) -> None:
    repo, (c1, _) = sb.repo()
    sb.write_beads([open_bead("demo-1")])
    sb.init_repo(repo, project="demo", store="demo-store")
    sb.run(repo, "register", "--bead", "demo-1", c1, check=True)
    disabled = sb.run(repo, "sync", "--remote", "origin", "--dry-run")
    assert disabled.returncode == 2
    assert "disabled" in disabled.stderr.lower()
    git(
        sb.root,
        "init",
        "--bare",
        "-q",
        "-b",
        "main",
        str(sb.root / "origin.git"),
        env=sb.env,
    )
    git(repo, "remote", "add", "origin", str(sb.root / "origin.git"), env=sb.env)
    git(repo, "remote", "add", "other", str(sb.root / "origin.git"), env=sb.env)
    sb.run(
        repo,
        "init",
        "--force",
        "--project",
        "demo",
        "--store",
        "demo-store",
        "--remote",
        "origin",
        check=True,
    )
    wrong = sb.run(repo, "sync", "--remote", "other", "--dry-run")
    assert wrong.returncode == 2
    assert "allowlisted" in wrong.stderr.lower()
    need_apply = sb.run(repo, "sync", "--remote", "origin")
    assert need_apply.returncode == 2


# --- live gc ---------------------------------------------------------------


def test_live_gc_import_commands_orders_and_config_validate(tmp_path: Path) -> None:
    gc_bin = os.environ.get("GC_TEST_BIN")
    if not gc_bin:
        pytest.skip("set GC_TEST_BIN to run real Gas City CLI integration tests")
    gc_path = Path(gc_bin)
    assert gc_path.is_file() and os.access(gc_path, os.X_OK)

    sys.path.insert(0, str(PACK_DIR.parent / "tests"))
    from gc_live_city import gc_output, run_gc, write_city  # type: ignore

    workspace = write_city(tmp_path, {"notes": PACK_DIR})
    # Validate config and load the namespaced command surface under a real gc.
    assert run_gc(gc_path, workspace, "config", "show", "--validate").returncode == 0
    listing = gc_output(gc_path, workspace, "notes", "--help")
    for verb in (
        "register",
        "add",
        "show",
        "bead",
        "context",
        "reconcile",
        "rebuild",
        "sync",
        "doctor",
        "init",
        "backfill",
    ):
        assert verb in listing
    help_add = gc_output(gc_path, workspace, "notes", "add", "--help")
    assert "--key" in help_add and "verification" in help_add
    orders = gc_output(gc_path, workspace, "order", "list")
    assert "git-notes-reconcile" in orders
    assert "git-notes-reconcile-on-close" in orders

    # Exercise pure-git commands through the real gc importer binding.
    repo = workspace.rig_dir
    env = dict(workspace.env)
    env.update(
        {
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "t@e",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "t@e",
        }
    )
    git(repo, "init", "-q", "-b", "main", env=env)
    (repo / "file.txt").write_text("hello\n", encoding="utf-8")
    git(repo, "add", "file.txt", env=env)
    git(repo, "commit", "-q", "-m", "one", env=env)
    commit = git(repo, "rev-parse", "HEAD", env=env).strip()
    init_res = run_gc(
        gc_path, workspace, "notes", "init", "--project", "demo", "--store", "demo"
    )
    assert init_res.returncode == 0, init_res.stderr
    show_res = run_gc(gc_path, workspace, "notes", "show", commit, "--json")
    assert show_res.returncode == 0, show_res.stderr
    assert json.loads(show_res.stdout)["records"] == []
