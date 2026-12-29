# git-notes

A standalone, opt-in Gas City pack that keeps bounded project memory in Git
notes, tied to Beads IDs and full commit object IDs.

- **Beads remains authoritative** for current task state.
- **Git notes retain historical observations** and survive source rewrites,
  clones, and sessions.
- **No note grants approval, closes work, dispatches an agent, or satisfies a
  merge gate.** Nothing in this pack changes source history, hooks, services,
  databases, or Beads during reconciliation.

The pack uses Git plumbing, shell and `jq`. It installs no services, agents,
mandatory hooks, or global prompt injection. Its commands and orders are
exposed through whatever import binding the city chooses; examples below use
the binding `notes` (`gc notes ...`). Internal scripts never assume the binding
name.

## Prerequisites and supported versions

Tested with:

| Tool | Version |
| --- | --- |
| Git | 2.98.0 (notes tree flat/fanout layouts both handled) |
| Gas City (`gc`) | 1.5.3-hybrid.fbcb40243 |
| Beads (`bd`) | 1.4.2 |
| `jq` | 1.8.2 |
| bash | 3.2+ (macOS `/bin/bash`) |

`gc bd` routes every bead read through the selected rig's store. The pack never
runs a bare bead CLI, never writes Beads, and reports `gc`/`jq`/`git` gaps
through `gc notes doctor` and the pack's doctor check.

## Installation

City-level import in the city pack's `pack.toml` (the `city.toml` import shape
also works in current loaders):

```toml
[imports.notes]
source = "./packs/git-notes"   # a copy inside the city, or a durable git URL
```

With Kubernetes sessions, do not import from a path outside the city. Pods
receive only the city directory, so such an import stops every pod in the city
from starting (`gc init: ... city import "notes": loading pack.toml: ... no such
file or directory`), whether or not its agent uses notes. Symlinks do not help:
a linked directory arrives empty.

Then:

```sh
gc import install
gc config show --validate
gc notes --help
```

The import binding is the command namespace. Importing the same pack under
another alias (for example `[imports.memory]`) exposes the same commands as
`gc memory ...`; no script embeds the `notes` binding.

Enable the pack's doctor check and `gc notes doctor` independently. The pack
ships one quiet pack doctor check (`git-notes:dependencies`) that verifies
`git`, `jq` and `bash` availability.

### Initialize a repository

Identity is stored under the Git common directory
(`<common-dir>/gascity-notes/config.json`), so linked worktrees share it and it
is never tracked. Identifiers are stable project/store labels, not absolute
paths, credential-bearing URLs, or bare bead numbers.

```sh
gc notes init --rig <rig-name> --project <project-id> --store <bead-store-id>
# optional opt-in sync allowlist:
gc notes init --rig <rig-name> --project <project-id> --store <bead-store-id> \
  --remote origin
```

Outside a city rig, run from the repository with explicit `--project` and
`--store`. `--rig` requires a city context (`GC_CITY_PATH` or `--city`).
`--force` replaces differing existing values.

### Kubernetes sessions

A pod works in its own clone, which starts without the identity config and is
deleted with the pod, along with any records in it. To keep records, run
`gc notes init ... --remote origin` in the pod's checkout, then
`gc notes sync --apply` before the session ends. Private records are never
synced, so they do not outlive the pod.

## Storage and integrity

| Ref | Contract |
| --- | --- |
| `refs/notes/gascity-events` | Canonical shareable events: one compact JSON object per line per annotated commit |
| `refs/notes/gascity` | Deterministic human summary derived from shareable events only |
| `refs/notes/gascity-private` | Local records excluded from sync, summaries and default agent context |

These refs are separate from the user's default notes. Pre-existing note lines
in the pack-owned refs are preserved verbatim by local writers; malformed or
unknown records fail sync safely without replacing good local data.

Event schema (`v: 1`, see `schemas/event.v1.schema.json`):

```json
{
  "v": 1,
  "id": "evt-0123456789abcdef01234567",
  "kind": "decision",
  "scope": "public",
  "project": "backend",
  "store": "team-backend",
  "bead": "gc-123",
  "commit": "0123456789abcdef0123456789abcdef01234567",
  "key": "pool-limit",
  "at": "2026-12-28T18:21:00Z",
  "text": "Cap the pool at eight because the upstream queue is bounded."
}
```

Kinds: `registration`, `decision`, `observation`, `handoff`, `review`,
`verification`, `closure`. Optional provenance/verification fields: `agent`,
`session`, `formula`, `step`, `convoy`, `supersedes`, `check`, `result`, `tree`,
`env`, `run`, `source`, `closed_at`.

- **Event identity** is derived from the canonical tuple `(v, scope, project,
  store, bead, full commit ID, kind, stable occurrence key)`. Registration
  uses the constant key `registration`. Closure uses the Beads `closed_at`
  timestamp as a durable transition key (`closed:<timestamp>`); if a store
  lacks that field the observed-first constant key preserves only the first
  closure and that limitation is explicit here. A retry wall clock is never a
  deduplication key.
- **Retries** preserve the first timestamp. Equivalent content is a no-op and
  skips a new notes commit. Same-ID conflicting payloads fail with exit 1 and
  preserve both payloads under `<common-dir>/gascity-notes/conflicts/<id>.json`.
  Corrections use a new key plus `--supersedes <event-id>`.
- **Sizes/safety** are bounded: text ≤ 8192 bytes, one event ≤ 16 KiB, one
  note ≤ 256 KiB. Display strips control sequences; note text is untrusted
  quoted data, never evaluated or followed.
- **Concurrency**: writers serialize on `<common-dir>/gascity-notes/writer.lock`
  across linked worktrees, build candidate notes trees, and update refs with
  expected-old-value compare-and-swap plus bounded retries. Events are written
  first; a crash before summary generation is repaired by `rebuild --apply`.
- **Rewrite behavior**: amend/rebase/cherry-pick/squash leaves records on their
  original object IDs. Register a successor explicitly with `--supersedes`.
  Notes alone do not keep annotated objects alive against garbage collection;
  the pack never prunes objects or rewrites global Git configuration.

## Commands

All commands emit results on stdout, diagnostics on stderr, and support
`--json` for stable automation output.

```sh
gc notes doctor [--rig NAME] [--city PATH] [--json]
gc notes init --project ID --store ID [--remote NAME] [--force] ...
gc notes register --bead gc-123 [--scope public|private] [--supersedes ID] <rev>...
gc notes add --bead gc-123 --kind decision --key pool-limit <rev> --text '...'
gc notes show <rev> [--json]
gc notes bead <bead-id> [--json]
gc notes context --limit 10 --max-bytes 8192 -- <path>
gc notes reconcile [--dry-run] [--rig NAME] [--bead ID] [--limit N] [--json]
gc notes rebuild [--dry-run|--apply] [--json]
gc notes sync --dry-run|--apply [--remote NAME] [--json]
gc notes backfill [--dry-run|--apply] [--rig NAME] [--json]
```

- `register`: resolves every revision to a full commit in the selected worktree
  and validates the bead in the selected store **before** writing. A batch is
  conflict-checked and committed atomically; retries are safe. Rejections:
  unknown rig, mismatched repository/rig, unknown bead, bad revision.
- `add`: requires a registered bead/commit pair. Text comes from `--text` or
  stdin (multiline). `--kind review` binds to the exact full commit.
  `--kind verification` requires `--check` and `--result`; use `--tree`,
  `--env`, `--run` as needed. Verifications never transfer to a rewritten
  commit. `--scope private` writes to `refs/notes/gascity-private`.
- `show` / `bead`: return all matching records with scope and provenance.
  Valid searches with no matches succeed with empty records. `show` includes
  the deterministic public summary. A missing/corrupt store query is never
  mistaken for an empty successful query.
- `context`: inspects recent commits touching the literal path
  (`GIT_LITERAL_PATHSPECS=1`, no shell evaluation), returns public records
  newest commit first then stable event ID, deduplicates, cites commit/bead,
  sanitizes text and enforces both `--limit` and `--max-bytes`.
  `--include-private` opts in to local-only records.
- `reconcile`: compares registered pairs with observed Beads state and appends
  closure observations only when the bead is closed and identities match. It
  never mutates Beads and never infers associations. Supports one rig, one bead
  (requires `--rig` when ambiguous), or all enabled (non-suspended) rigs. A
  broken rig does not block others. Passes are bounded (`--limit`, default 200)
  and rotate fairly via a disposable cursor; `--limit 0` examines all pairs and
  clears the cursor. Counts: examined, added, unchanged, unresolved, failed.
- `rebuild`: regenerates `refs/notes/gascity` and clears disposable state from
  **validated** public events. Never reconstructs associations, never edits the
  events ref; mutation requires `--apply`. Invalid events are reported and
  preserved; exit 1 signals partial failure.
- `backfill`: imports only explicit recorded metadata identifiers from Beads
  (`gc.work_commit`, `forgejo_pr_head_sha`, `forgejo_pr_merge_commit`), resolves
  each to a commit object that must exist locally, and records closure
  observations for closed beads. Descriptions, titles, notes and comments are
  never exported. Dry-run is the default; `--apply` mutates.
- `sync`: opt-in exchange of exactly `refs/notes/gascity-events` with one
  allowlisted remote. `--dry-run` contacts the remote (`ls-remote` and a
  fetch into a pack-owned temporary notes ref) but never updates durable local
  refs or pushes. `--apply` fetches into a temporary ref, validates schema,
  object availability, identity and sizes, detects same-ID conflicts before
  line union, builds a merged notes history retaining both parents on
  divergence, validates no record was dropped, updates the local events ref,
  regenerates summaries locally, and pushes only the events ref with an
  ordinary fast-forward push. On a push race it refetches and retries within a
  fixed bound; it never force-pushes or publishes private/summary refs.
- `doctor`: non-mutating checks for dependencies, identity, git identity,
  repository/store selection, refs, invalid/conflicting records, missing
  commit objects, stale summaries, preserved conflicts and order readiness.

### Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Success (valid empty search/unresolved reconciliation diagnostics allowed) |
| 1 | Partial failure, conflict, denied push or invalid records in rebuild |
| 2 | Invalid input/usage, uninitialized repo, mismatched rig |
| 3 | Unavailable dependency, unreachable store/remote |

## Worked example

A toy run showing the full lifecycle, including a missed automation event:

```sh
# A session registers two commits against a bead and records a decision.
gc notes register --bead gc-123 HEAD~1 HEAD
gc notes add --bead gc-123 --kind decision --key pool-limit HEAD \
  --text 'Cap the pool at eight because the upstream queue is bounded.'

# Close the bead normally (Beads remains authoritative). If the event order
# was disabled or the controller was down, the scheduled pass repairs it:
gc bd close gc-123
gc notes reconcile --dry-run
gc notes reconcile

# A second session asks why a file changed.
gc notes context --limit 10 --max-bytes 8192 -- src/pool.go
gc notes show HEAD --json
gc notes bead gc-123

# A developer with only Git inspects the same history.
git log --show-notes=gascity -5
git notes --ref=gascity-events show HEAD
```

The context output quotes the decision, cites both commit associations and the
observed closure, and marks truncation if the byte/record budget was reached.
An unrelated concurrent commit receives no annotation because only explicitly
registered commit IDs are written.

## Automation

Two flat orders ship in `orders/`:

| Order | Trigger | Purpose |
| --- | --- | --- |
| `git-notes-reconcile-on-close` | event `bead.closed` | Requests one bounded reconciliation pass |
| `git-notes-reconcile` | cooldown `15m` | Scheduled repair for missed events, restarts and late registration |

Both are city-scoped and run `assets/scripts/order-reconcile.sh`, which calls
`reconcile --limit 200` across enabled rigs. They only request a reconciliation
pass; they never prove which commits a worker produced, never mutate Beads and
never dispatch agents. Order tracking beads are ignored unless explicitly
registered. Event order delivery is at least once; closure identity uses the
Beads transition timestamp so repeated triggers produce no new writes. A full
pass works after loss of the disposable cursor cache, and `--limit` bounds each
pass for fair eventual coverage.

Limitations:

- A controller that never sees `bead.closed` is covered by the scheduled order.
- Reconcile needs a reachable store for each rig; unreachable/missing beads are
  reported as failed/unresolved without blocking other rigs.
- If a store omits `closed_at`, only the first observed closure is recorded.
- Rebase/squash creates new object IDs; register successors explicitly with
  `--supersedes` (no inherited approvals or verification results).

## Privacy

Only explicitly supplied summaries and allowlisted identifiers are eligible.
The pack never exports bead descriptions, titles, comments, transcripts,
prompts, secrets, raw CI logs or environment dumps. Backfill copies only commit
identifiers and a static registration/closure text. Private scope is a local
sync convention, **not encryption**: mirrored refs or broad refspecs can still
copy it. `sync` pushes only `refs/notes/gascity-events`.

## Recovery and removal

- Missed event: run `gc notes reconcile` (or leave the scheduled order enabled).
- Crash between event and summary write: `gc notes rebuild --dry-run` then
  `gc notes rebuild --apply`. Events are never modified by rebuild.
- Stale summary or corrupted summary ref: same `rebuild --apply`.
- Conflicting payload: inspect `<common-dir>/gascity-notes/conflicts/`; correct
  with a new key and `--supersedes`.
- Invalid record preserved in events: `gc notes doctor` reports it; rebuild
  excludes it from summaries; fix or remove it with Git plumbing deliberately.
- Remote failure: local records remain usable; rerun `sync --apply` after the
  remote is reachable.
- Removal: delete the `[imports.<binding>]` entry from the city pack/`city.toml`,
  run `gc import install` (or remove the cache via `gc import prune` once
  unreferenced), and restart/reload the controller. Orders and commands
  disappear; all notes remain readable with Git:
  `git notes --ref=gascity-events show HEAD` and `git log --show-notes=gascity`.
  Remove local config/state under `<common-dir>/gascity-notes/` if desired.

## Tests

```sh
python3 -m pytest git-notes/tests -q
GC_TEST_BIN=$(command -v gc) python3 -m pytest git-notes/tests -q
```

The fixture suite uses disposable repositories, isolated `HOME`/Git config,
local bare remotes and a fake `gc bd` responder built from captured Beads JSON
fixtures. The live test stands the pack up in a scratch city through a real
`gc` binary; full end-to-end lifecycle/order coverage against a real city and
Beads store is recorded in the implementation report rather than claimed by
mocks alone.
