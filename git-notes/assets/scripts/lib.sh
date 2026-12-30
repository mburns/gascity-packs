#!/usr/bin/env bash
# Shared primitives for the git-notes pack.
#
# Sourced by assets/scripts/git-notes. Everything here is POSIX-shell
# compatible with bash 3.2 (macOS), uses git plumbing and jq, and treats
# note text as untrusted quoted data.

EVENTS_REF="refs/notes/gascity-events"
SUMMARY_REF="refs/notes/gascity"
PRIVATE_REF="refs/notes/gascity-private"
TMP_REF_ROOT="refs/notes/gascity-notes-tmp"

MAX_TEXT_BYTES=8192
MAX_KEY_LEN=128
MAX_ID_LEN=64
MAX_BEAD_LEN=128
MAX_EVENT_BYTES=16384
MAX_NOTE_BYTES=262144

EXIT_OK=0
EXIT_PARTIAL=1
EXIT_INVALID=2
EXIT_DEP=3

PROG="${PROG:-git-notes}"

err() {
    printf '%s: %s\n' "$PROG" "$*" >&2
}

die() {
    err "$*"
    exit "$EXIT_INVALID"
}

dep_die() {
    err "$*"
    exit "$EXIT_DEP"
}

warn() {
    printf '%s: warning: %s\n' "$PROG" "$*" >&2
}

need_cmd() {
    command -v "$1" >/dev/null 2>&1 || dep_die "required dependency not found: $1"
}

now_utc() {
    date -u +%Y-%m-%dT%H:%M:%SZ
}

trim() {
    local s="$1"
    s="${s#"${s%%[![:space:]]*}"}"
    s="${s%"${s##*[![:space:]]}"}"
    printf '%s' "$s"
}

# --- path / git context ----------------------------------------------------

abs_dir() {
    (cd "$1" 2>/dev/null && pwd -P)
}

git_common_dir() {
    local repo="$1" common
    common=$(git -C "$repo" rev-parse --git-common-dir 2>/dev/null) || return 1
    case "$common" in
        /*) abs_dir "$common" ;;
        *) abs_dir "$repo/$common" ;;
    esac
}

git_top_level() {
    git -C "$1" rev-parse --show-toplevel 2>/dev/null
}

object_format_len() {
    local fmt
    fmt=$(git -C "$1" rev-parse --show-object-format 2>/dev/null || printf 'sha1')
    case "$fmt" in
        sha256) printf '64' ;;
        *) printf '40' ;;
    esac
}

resolve_revision() {
    local repo="$1" rev="$2"
    [ -n "$rev" ] || return 1
    git -C "$repo" rev-parse --verify --end-of-options "${rev}^{commit}" 2>/dev/null
}

is_full_object_id() {
    local id="$1" len
    len=${#id}
    case "$len" in
        40|64) ;;
        *) return 1 ;;
    esac
    case "$id" in
        *[!0-9a-f]*) return 1 ;;
    esac
    return 0
}

# --- validation ------------------------------------------------------------

validate_ident() {
    local value="$1" label="$2"
    [ -n "$value" ] || { err "$label must not be empty"; return 1; }
    [ "${#value}" -le "$MAX_ID_LEN" ] || { err "$label is too long (max $MAX_ID_LEN)"; return 1; }
    case "$value" in
        *"://"*|*/*|*@*|.*) err "$label must be a stable identifier, not a path or URL: $value"; return 1 ;;
    esac
    case "$value" in
        *[!A-Za-z0-9._-]*) err "$label contains invalid characters: $value"; return 1 ;;
    esac
    case "$value" in
        [0-9]*) ;; # may start with a digit, but reject all-digits below
    esac
    case "$value" in
        *[!0-9]*) ;;
        *) err "$label must not be a bare number: $value"; return 1 ;;
    esac
    return 0
}

validate_bead_id() {
    local value="$1"
    [ -n "$value" ] || { err "bead id must not be empty"; return 1; }
    [ "${#value}" -le "$MAX_BEAD_LEN" ] || { err "bead id is too long"; return 1; }
    case "$value" in
        *[!A-Za-z0-9._:-]*) err "bead id contains invalid characters: $value"; return 1 ;;
    esac
    return 0
}

validate_key() {
    local value="$1"
    [ -n "$value" ] || { err "--key must not be empty"; return 1; }
    [ "${#value}" -le "$MAX_KEY_LEN" ] || { err "--key is too long (max $MAX_KEY_LEN)"; return 1; }
    case "$value" in
        *[!A-Za-z0-9._:-]*) err "--key contains invalid characters: $value"; return 1 ;;
    esac
    return 0
}

is_valid_scope() {
    [ "$1" = "public" ] || [ "$1" = "private" ]
}

EVENT_VALIDATE_JQ='
type == "object" and
.v == 1 and
(.id | (type == "string" and test("^evt-[0-9a-f]{16,64}$"))) and
(.kind | (type == "string" and test("^(registration|decision|observation|handoff|review|verification|closure)$"))) and
(.scope | (type == "string" and (. == "public" or . == "private"))) and
(.project | (type == "string" and test("^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"))) and
(.store | (type == "string" and test("^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"))) and
(.bead | (type == "string" and test("^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$"))) and
(.commit | (type == "string" and test("^[0-9a-f]{40}$|^[0-9a-f]{64}$"))) and
(.key | (type == "string" and test("^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$"))) and
(.at | (type == "string" and test("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$"))) and
(.text | (type == "string" and (utf8bytelength <= 8192))) and
(if has("agent") then (.agent | (type == "string" and length > 0 and length <= 128)) else true end) and
(if has("session") then (.session | (type == "string" and length > 0 and length <= 128)) else true end) and
(if has("formula") then (.formula | (type == "string" and length > 0 and length <= 128)) else true end) and
(if has("step") then (.step | (type == "string" and length > 0 and length <= 128)) else true end) and
(if has("convoy") then (.convoy | (type == "string" and length > 0 and length <= 128)) else true end) and
(if has("supersedes") then (.supersedes | (type == "string" and test("^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$"))) else true end) and
(if has("check") then (.check | (type == "string" and length > 0 and length <= 256)) else true end) and
(if has("result") then (.result | (type == "string" and length > 0 and length <= 128)) else true end) and
(if has("tree") then (.tree | (type == "string" and test("^[0-9a-f]{40}$|^[0-9a-f]{64}$"))) else true end) and
(if has("env") then (.env | (type == "string" and length > 0 and length <= 256)) else true end) and
(if has("run") then (.run | (type == "string" and length > 0 and length <= 256)) else true end) and
(if has("source") then (.source | (type == "string" and length > 0 and length <= 128)) else true end) and
(if has("closed_at") then (.closed_at | (type == "string" and test("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\\.[0-9]+)?Z$"))) else true end) and
((keys - ["v","id","kind","scope","project","store","bead","commit","key","at","text","agent","session","formula","step","convoy","supersedes","check","result","tree","env","run","source","closed_at"]) | length == 0)
'

validate_event_line() {
    local line="$1" bytes
    bytes=$(printf '%s' "$line" | LC_ALL=C wc -c | tr -d ' ')
    [ "$bytes" -le "$MAX_EVENT_BYTES" ] || return 1
    printf '%s' "$line" | jq -e "$EVENT_VALIDATE_JQ" >/dev/null 2>&1
}

notes_valid_events() {
    # notes_valid_events REPO REF -> every event validate_event_line accepts, one
    # per line, in commit order
    local repo="$1" ref="$2"
    git -C "$repo" show-ref --verify --quiet "$ref" || return 0
    git -C "$repo" notes --ref="$ref" list 2>/dev/null | LC_ALL=C sort -k2 | cut -d' ' -f1 \
        | git -C "$repo" cat-file --batch 2>/dev/null \
        | jq -R -c --argjson max "$MAX_EVENT_BYTES" \
            "select(utf8bytelength <= \$max) | fromjson? | select(try ($EVENT_VALIDATE_JQ) catch false)"
}

canonical_event_line() {
    printf '%s' "$1" | jq -cS .
}

event_content_without_at() {
    printf '%s' "$1" | jq -cS 'del(.at)'
}

# --- event identity --------------------------------------------------------

event_id_for() {
    local repo="$1" kind="$2" scope="$3" project="$4" store="$5" bead="$6" commit="$7" key="$8"
    local canonical hash
    canonical=$(jq -cn \
        --argjson v 1 \
        --arg scope "$scope" \
        --arg project "$project" \
        --arg store "$store" \
        --arg bead "$bead" \
        --arg commit "$commit" \
        --arg kind "$kind" \
        --arg key "$key" \
        '[$v, $scope, $project, $store, $bead, $commit, $kind, $key] | @json') || return 1
    hash=$(printf '%s' "$canonical" | git -C "$repo" hash-object --stdin 2>/dev/null) || return 1
    printf 'evt-%s\n' "${hash:0:24}"
}

verify_event_identity() {
    # verify_event_identity REPO EVENT_JSON
    local repo="$1" line="$2" expected actual kind scope project store bead commit key
    expected=$(printf '%s' "$line" | jq -r '.id')
    kind=$(printf '%s' "$line" | jq -r '.kind')
    scope=$(printf '%s' "$line" | jq -r '.scope')
    project=$(printf '%s' "$line" | jq -r '.project')
    store=$(printf '%s' "$line" | jq -r '.store')
    bead=$(printf '%s' "$line" | jq -r '.bead')
    commit=$(printf '%s' "$line" | jq -r '.commit')
    key=$(printf '%s' "$line" | jq -r '.key')
    actual=$(event_id_for "$repo" "$kind" "$scope" "$project" "$store" "$bead" "$commit" "$key") || return 1
    [ "$expected" = "$actual" ]
}

# --- notes ref plumbing ----------------------------------------------------

ref_exists_any() {
    git -C "$1" show-ref --verify --quiet "$2"
}

ref_commit_checked() {
    # Echo the commit the ref points at, or nothing if the ref is absent.
    # Returns non-zero when the ref exists but is not a notes commit.
    local repo="$1" ref="$2" commit
    if git -C "$repo" show-ref --verify --quiet "$ref"; then
        commit=$(git -C "$repo" rev-parse --verify --quiet "${ref}^{commit}" 2>/dev/null || true)
        [ -n "$commit" ] || return 1
        printf '%s\n' "$commit"
    fi
    return 0
}

notes_list_commits() {
    local repo="$1" ref="$2"
    if git -C "$repo" show-ref --verify --quiet "$ref"; then
        git -C "$repo" notes --ref="$ref" list 2>/dev/null | awk '{print $2}' | LC_ALL=C sort -u
    fi
}

notes_show_note() {
    local repo="$1" ref="$2" commit="$3"
    git -C "$repo" show-ref --verify --quiet "$ref" || return 1
    git -C "$repo" notes --ref="$ref" show "$commit" 2>/dev/null
}

filter_valid_event_lines() {
    # filter_valid_event_lines FILE -> canonical valid events, one per line
    local file="$1"
    jq -R -c "fromjson? | select($EVENT_VALIDATE_JQ)" "$file" 2>/dev/null || true
}

lines_count() {
    if [ -f "$1" ]; then
        wc -l < "$1" | tr -d ' '
    else
        printf '0'
    fi
}

note_tree_is_fanout() {
    # note_tree_is_fanout REPO BASE_COMMIT -> 0 if existing note paths use fanout
    local repo="$1" base="$2" first
    [ -n "$base" ] || return 1
    first=$(git -C "$repo" ls-tree -r --name-only "$base" 2>/dev/null | head -n 1)
    case "$first" in
        */*) return 0 ;;
        *) return 1 ;;
    esac
}

note_paths_for_commit() {
    # note_paths_for_commit REPO BASE_COMMIT COMMIT -> paths in BASE tree
    # matching COMMIT (git notes may store flat or fanout paths).
    local repo="$1" base="$2" commit="$3"
    [ -n "$base" ] || return 0
    git -C "$repo" ls-tree -r --name-only "$base" 2>/dev/null | awk -v c="$commit" '
        { p=$0; gsub("/", "", p); if (p == c) print $0 }
    '
}

canonical_note_path() {
    local repo="$1" base="$2" commit="$3" first
    if [ -n "$base" ] && note_tree_is_fanout "$repo" "$base"; then
        printf '%s/%s\n' "${commit:0:2}" "${commit:2}"
    else
        printf '%s\n' "$commit"
    fi
}

build_notes_tree() {
    # build_notes_tree REPO BASE_COMMIT STAGE_DIR -> tree oid
    # STAGE_DIR/set/<commit> holds note text; STAGE_DIR/remove/<commit> marks removal.
    local repo="$1" base="$2" stage="$3"
    local tmpdir idx f commit path blob tree p
    tmpdir=$(mktemp -d "${TMPDIR:-/tmp}/git-notes-tree.XXXXXX") || return 1
    idx="$tmpdir/index"
    if [ -n "$base" ]; then
        GIT_INDEX_FILE="$idx" git -C "$repo" read-tree "$base" || { rm -rf "$tmpdir"; return 1; }
    else
        GIT_INDEX_FILE="$idx" git -C "$repo" read-tree --empty || { rm -rf "$tmpdir"; return 1; }
    fi
    if [ -d "$stage/set" ]; then
        for f in "$stage/set"/*; do
            [ -f "$f" ] || continue
            commit=$(basename "$f")
            path=""
            for p in $(note_paths_for_commit "$repo" "$base" "$commit"); do
                if [ -z "$path" ]; then
                    path="$p"
                else
                    GIT_INDEX_FILE="$idx" git -C "$repo" update-index --force-remove "$p" || { rm -rf "$tmpdir"; return 1; }
                fi
            done
            [ -n "$path" ] || path=$(canonical_note_path "$repo" "$base" "$commit")
            blob=$(git -C "$repo" hash-object -w --stdin < "$f") || { rm -rf "$tmpdir"; return 1; }
            GIT_INDEX_FILE="$idx" git -C "$repo" update-index --add --cacheinfo "100644,$blob,$path" \
                || { rm -rf "$tmpdir"; return 1; }
        done
    fi
    if [ -d "$stage/remove" ]; then
        for f in "$stage/remove"/*; do
            [ -f "$f" ] || continue
            commit=$(basename "$f")
            for p in $(note_paths_for_commit "$repo" "$base" "$commit"); do
                GIT_INDEX_FILE="$idx" git -C "$repo" update-index --force-remove "$p" \
                    || { rm -rf "$tmpdir"; return 1; }
            done
        done
    fi
    tree=$(GIT_INDEX_FILE="$idx" git -C "$repo" write-tree) || { rm -rf "$tmpdir"; return 1; }
    rm -rf "$tmpdir"
    printf '%s\n' "$tree"
}

new_notes_commit() {
    # new_notes_commit REPO TREE MESSAGE PARENT1 [PARENT2]
    local repo="$1" tree="$2" msg="$3" p1="${4:-}" p2="${5:-}"
    if [ -n "$p1" ] && [ -n "$p2" ]; then
        git -C "$repo" commit-tree "$tree" -p "$p1" -p "$p2" -m "$msg"
    elif [ -n "$p1" ]; then
        git -C "$repo" commit-tree "$tree" -p "$p1" -m "$msg"
    else
        git -C "$repo" commit-tree "$tree" -m "$msg"
    fi
}

cas_update_ref() {
    # cas_update_ref REPO REF NEW OLD MESSAGE
    local repo="$1" ref="$2" new="$3" old="$4" msg="$5" len zero
    len=$(object_format_len "$repo")
    if [ -n "$old" ]; then
        zero="$old"
    else
        zero=$(printf '%*s' "$len" '' | tr ' ' '0')
    fi
    git -C "$repo" update-ref -m "$msg" "$ref" "$new" "$zero"
}

LOCK_DIR=""
release_lock() {
    if [ -n "${LOCK_DIR:-}" ]; then
        rmdir "$LOCK_DIR" 2>/dev/null || true
        LOCK_DIR=""
    fi
}

acquire_lock() {
    local common="$1" base lock i=0
    base="$common/gascity-notes"
    mkdir -p "$base" || return 1
    lock="$base/writer.lock"
    while ! mkdir "$lock" 2>/dev/null; do
        i=$((i + 1))
        if [ "$i" -ge 600 ]; then
            err "timed out waiting for notes writer lock: $lock"
            return 1
        fi
        sleep 0.05 2>/dev/null || sleep 1
    done
    LOCK_DIR="$lock"
    trap 'release_lock' EXIT INT TERM HUP
    return 0
}

record_conflict() {
    # record_conflict COMMON ID EXISTING_JSON INCOMING_JSON
    local common="$1" id="$2" existing="$3" incoming="$4" dir tmp
    dir="$common/gascity-notes/conflicts"
    mkdir -p "$dir" || return 1
    tmp=$(mktemp "${TMPDIR:-/tmp}/git-notes-conflict.XXXXXX") || return 1
    if jq -cn --arg id "$id" --argjson existing "$existing" --argjson incoming "$incoming" \
        '{v:1,id:$id,existing:$existing,incoming:$incoming}' > "$tmp"; then
        mv "$tmp" "$dir/$id.json" || { rm -f "$tmp"; return 1; }
    else
        rm -f "$tmp"
        return 1
    fi
}

event_line_by_id() {
    # event_line_by_id NOTE_FILE EVENT_ID -> canonical existing event line
    local file="$1" id="$2"
    [ -f "$file" ] || return 1
    jq -R -c --arg id "$id" 'fromjson? | select(type == "object" and .id == $id)' "$file" 2>/dev/null | head -n 1
}

merge_event_lines() {
    # merge_event_lines EXISTING_FILE INCOMING_FILE OUT_FILE COMMON_DIR
    # Preserves existing lines verbatim, appends canonical new events sorted,
    # keeps the first timestamp on an equivalent retry, and surfaces a conflict
    # (preserving both payloads) when one ID carries conflicting content.
    local existing="$1" incoming="$2" out="$3" common="$4"
    local tmp_new line canon id found existing_line incoming_no_at existing_no_at
    : > "$out"
    if [ -f "$existing" ]; then
        cat "$existing" >> "$out"
    fi
    tmp_new="${out}.new"
    : > "$tmp_new"
    while IFS= read -r line || [ -n "$line" ]; do
        [ -n "$line" ] || continue
        canon=$(canonical_event_line "$line") || { rm -f "$tmp_new"; return 1; }
        id=$(printf '%s' "$canon" | jq -r '.id')
        found=$(event_line_by_id "$out" "$id" || true)
        if [ -z "$found" ] && [ -s "$tmp_new" ]; then
            found=$(event_line_by_id "$tmp_new" "$id" || true)
        fi
        if [ -n "$found" ]; then
            existing_no_at=$(event_content_without_at "$found")
            incoming_no_at=$(event_content_without_at "$canon")
            if [ "$existing_no_at" = "$incoming_no_at" ]; then
                continue
            fi
            record_conflict "$common" "$id" "$found" "$canon" || true
            err "event conflict for $id: existing and incoming payloads differ; preserved in $common/gascity-notes/conflicts/$id.json"
            rm -f "$tmp_new"
            return 1
        fi
        printf '%s\n' "$canon" >> "$tmp_new"
    done < "$incoming"
    if [ -s "$tmp_new" ]; then
        LC_ALL=C sort -u "$tmp_new" >> "$out"
    fi
    rm -f "$tmp_new"
    return 0
}

# --- summaries -------------------------------------------------------------

summary_from_valid_events() {
    # summary_from_valid_events COMMIT VALID_EVENTS_FILE -> summary text or empty
    local commit="$1" events="$2"
    [ -s "$events" ] || return 0
    jq -r -s --arg commit "$commit" '
        sort_by(.bead, .kind, .id)
        | "gascity notes summary v1",
          "commit: \($commit)",
          "project: \(.[0].project) store: \(.[0].store)",
          (.[] |
            "- [\(.kind)] bead=\(.bead) key=\(.key) at=\(.at) id=\(.id)"
            + (if .supersedes then " supersedes=\(.supersedes)" else "" end)
            + (if .check then " check=\(.check)" else "" end)
            + (if .result then " result=\(.result)" else "" end)
            + "\n  "
            + ((.text // "")
                | gsub("[\u0000-\u001f\u007f-\u009f]"; " ")
                | gsub(" +"; " ")
                | .[0:1000])
          )
    ' "$events"
}

expected_summary_for_commit() {
    # expected_summary_for_commit REPO COMMIT [REF] -> stdout summary
    local repo="$1" commit="$2" ref="${3:-$EVENTS_REF}" tmp valid
    tmp=$(mktemp -d "${TMPDIR:-/tmp}/git-notes-summary.XXXXXX") || return 1
    if notes_show_note "$repo" "$ref" "$commit" > "$tmp/note" 2>/dev/null; then
        jq -R -c --arg c "$commit" "fromjson? | select($EVENT_VALIDATE_JQ) | select(.scope == \"public\" and .commit == \$c)" \
            "$tmp/note" > "$tmp/valid" 2>/dev/null || : > "$tmp/valid"
        summary_from_valid_events "$commit" "$tmp/valid"
    fi
    rm -rf "$tmp"
    return 0
}

summary_expected_lines() {
    # summary_expected_lines COMMIT VALID_PUBLIC_EVENTS_FILE
    summary_from_valid_events "$1" "$2"
}

update_summary_ref_for_commits() {
    # update_summary_ref_for_commits REPO COMMON COMMITS_FILE [DRY_RUN]
    # Regenerates summary notes for the listed commits from the current events
    # ref. Sets SUMMARY_CHANGED=1 when the summary ref moved (or would move).
    local repo="$1" common="$2" commits_file="$3" dry_run="${4:-0}"
    local attempt=1 max_attempts=5 tmp old stage commit expected current changed=0
    SUMMARY_CHANGED=0
    tmp=$(mktemp -d "${TMPDIR:-/tmp}/git-notes-summary-ref.XXXXXX") || return 1
    while [ "$attempt" -le "$max_attempts" ]; do
        old=$(ref_commit_checked "$repo" "$SUMMARY_REF") || {
            err "incompatible summary ref $SUMMARY_REF"
            rm -rf "$tmp"
            return 1
        }
        stage="$tmp/stage-$attempt"
        rm -rf "$stage"
        mkdir -p "$stage/set" "$stage/remove"
        changed=0
        while IFS= read -r commit || [ -n "$commit" ]; do
            [ -n "$commit" ] || continue
            expected="$tmp/expected"
            expected_summary_for_commit "$repo" "$commit" "$EVENTS_REF" > "$expected"
            current="$tmp/current"
            if notes_show_note "$repo" "$SUMMARY_REF" "$commit" > "$current" 2>/dev/null; then
                if cmp -s "$expected" "$current"; then
                    continue
                fi
            else
                [ -s "$expected" ] || continue
            fi
            changed=1
            if [ -s "$expected" ]; then
                cp "$expected" "$stage/set/$commit"
            else
                : > "$stage/remove/$commit"
            fi
        done < "$commits_file"
        if [ "$changed" -eq 0 ]; then
            rm -rf "$tmp"
            SUMMARY_CHANGED=0
            return 0
        fi
        if [ "$dry_run" = "1" ]; then
            rm -rf "$tmp"
            SUMMARY_CHANGED=1
            return 0
        fi
        local tree new
        tree=$(build_notes_tree "$repo" "$old" "$stage") || { rm -rf "$tmp"; return 1; }
        new=$(new_notes_commit "$repo" "$tree" "gascity notes: update summaries" "$old") || { rm -rf "$tmp"; return 1; }
        if cas_update_ref "$repo" "$SUMMARY_REF" "$new" "$old" "gascity notes: update summaries"; then
            rm -rf "$tmp"
            SUMMARY_CHANGED=1
            return 0
        fi
        attempt=$((attempt + 1))
        sleep 0.02 2>/dev/null || sleep 1
    done
    rm -rf "$tmp"
    err "could not update summary ref after $max_attempts attempts"
    return 1
}

rebuild_summary_ref() {
    # rebuild_summary_ref REPO COMMON [DRY_RUN]
    # Rebuilds refs/notes/gascity from scratch from validated public events.
    local repo="$1" common="$2" dry_run="${3:-0}"
    local attempt=1 max_attempts=5 tmp old events_commit commit expected file
    local expected_dir changed
    REBUILD_COMMITS=0
    REBUILD_EVENTS=0
    REBUILD_INVALID=0
    REBUILD_CHANGED=0
    tmp=$(mktemp -d "${TMPDIR:-/tmp}/git-notes-rebuild.XXXXXX") || return 1
    mkdir -p "$tmp/expected"
    events_commit=$(ref_commit_checked "$repo" "$EVENTS_REF") || {
        err "incompatible events ref $EVENTS_REF"
        rm -rf "$tmp"
        return 1
    }
    if [ -n "$events_commit" ]; then
        notes_list_commits "$repo" "$EVENTS_REF" > "$tmp/commits"
        while IFS= read -r commit || [ -n "$commit" ]; do
            [ -n "$commit" ] || continue
            file="$tmp/note"
            if ! notes_show_note "$repo" "$EVENTS_REF" "$commit" > "$file" 2>/dev/null; then
                continue
            fi
            : > "$tmp/valid"
            while IFS= read -r line || [ -n "$line" ]; do
                [ -n "$line" ] || continue
                if validate_event_line "$line"; then
                    printf '%s' "$line" | jq -cS --arg c "$commit" 'select(.scope == "public" and .commit == $c)' >> "$tmp/valid" 2>/dev/null || true
                    REBUILD_EVENTS=$((REBUILD_EVENTS + 1))
                else
                    REBUILD_INVALID=$((REBUILD_INVALID + 1))
                fi
            done < "$file"
            if [ -s "$tmp/valid" ]; then
                summary_from_valid_events "$commit" "$tmp/valid" > "$tmp/expected/$commit"
                REBUILD_COMMITS=$((REBUILD_COMMITS + 1))
            fi
        done < "$tmp/commits"
    fi
    while [ "$attempt" -le "$max_attempts" ]; do
        old=$(ref_commit_checked "$repo" "$SUMMARY_REF") || {
            err "incompatible summary ref $SUMMARY_REF"
            rm -rf "$tmp"
            return 1
        }
        local stage="$tmp/stage-$attempt"
        rm -rf "$stage"
        mkdir -p "$stage/set" "$stage/remove"
        changed=0
        # Expected summaries.
        for f in "$tmp/expected"/*; do
            [ -f "$f" ] || continue
            commit=$(basename "$f")
            if notes_show_note "$repo" "$SUMMARY_REF" "$commit" > "$tmp/current" 2>/dev/null && cmp -s "$f" "$tmp/current"; then
                continue
            fi
            changed=1
            cp "$f" "$stage/set/$commit"
        done
        # Existing summaries that should no longer exist.
        if [ -n "$old" ]; then
            while IFS= read -r commit || [ -n "$commit" ]; do
                [ -n "$commit" ] || continue
                [ -f "$tmp/expected/$commit" ] && continue
                changed=1
                : > "$stage/remove/$commit"
            done <<EOF
$(notes_list_commits "$repo" "$SUMMARY_REF")
EOF
        fi
        if [ "$changed" -eq 0 ]; then
            rm -rf "$tmp"
            REBUILD_CHANGED=0
            return 0
        fi
        if [ "$dry_run" = "1" ]; then
            rm -rf "$tmp"
            REBUILD_CHANGED=1
            return 0
        fi
        local tree new
        tree=$(build_notes_tree "$repo" "$old" "$stage") || { rm -rf "$tmp"; return 1; }
        new=$(new_notes_commit "$repo" "$tree" "gascity notes: rebuild summaries" "$old") || { rm -rf "$tmp"; return 1; }
        if cas_update_ref "$repo" "$SUMMARY_REF" "$new" "$old" "gascity notes: rebuild summaries"; then
            rm -rf "$tmp"
            REBUILD_CHANGED=1
            return 0
        fi
        attempt=$((attempt + 1))
        sleep 0.02 2>/dev/null || sleep 1
    done
    rm -rf "$tmp"
    err "could not rebuild summary ref after $max_attempts attempts"
    return 1
}

# --- event writes ----------------------------------------------------------

APPLY_CHANGED=0
APPLY_ADDED=0
APPLY_UNCHANGED=0

apply_events_to_ref() {
    # apply_events_to_ref REPO COMMON REF INPUT_JSONL
    # Writes validated events to a notes ref under the common-dir writer lock
    # with compare-and-swap ref updates and bounded retries. Preserves existing
    # lines; skips identical writes; regenerates summaries for the public ref.
    local repo="$1" common="$2" ref="$3" input="$4"
    local attempt=1 max_attempts=5 tmp old stage commit existing incoming merged
    local line canon new_count unchanged_count conflict=0
    APPLY_CHANGED=0
    APPLY_ADDED=0
    APPLY_UNCHANGED=0
    acquire_lock "$common" || return 1
    tmp=$(mktemp -d "${TMPDIR:-/tmp}/git-notes-apply.XXXXXX") || { release_lock; return 1; }
    jq -r 'select(type == "object") | .commit' "$input" | LC_ALL=C sort -u > "$tmp/commits"
    while [ "$attempt" -le "$max_attempts" ]; do
        old=$(ref_commit_checked "$repo" "$ref") || {
            err "incompatible notes ref $ref"
            rm -rf "$tmp"; release_lock; return 1
        }
        stage="$tmp/stage-$attempt"
        rm -rf "$stage"
        mkdir -p "$stage/set" "$stage/remove"
        new_count=0
        unchanged_count=0
        conflict=0
        while IFS= read -r commit || [ -n "$commit" ]; do
            [ -n "$commit" ] || continue
            existing="$tmp/existing-$commit"
            if notes_show_note "$repo" "$ref" "$commit" > "$existing" 2>/dev/null; then
                :
            else
                : > "$existing"
            fi
            incoming="$tmp/incoming-$commit"
            jq -cS --arg c "$commit" 'select(.commit == $c)' "$input" > "$incoming"
            merged="$tmp/merged-$commit"
            if ! merge_event_lines "$existing" "$incoming" "$merged" "$common"; then
                conflict=1
                break
            fi
            if ! cmp -s "$existing" "$merged"; then
                # Count events added to this commit's note.
                while IFS= read -r line || [ -n "$line" ]; do
                    [ -n "$line" ] || continue
                    new_count=$((new_count + 1))
                done < <(comm -13 <(LC_ALL=C sort -u "$existing") <(LC_ALL=C sort -u "$merged"))
                cp "$merged" "$stage/set/$commit"
            else
                while IFS= read -r line || [ -n "$line" ]; do
                    [ -n "$line" ] || continue
                    unchanged_count=$((unchanged_count + 1))
                done < "$incoming"
            fi
            if [ -f "$stage/set/$commit" ]; then
                local bytes
                bytes=$(LC_ALL=C wc -c < "$stage/set/$commit" | tr -d ' ')
                if [ "$bytes" -gt "$MAX_NOTE_BYTES" ]; then
                    err "note for $commit exceeds $MAX_NOTE_BYTES bytes"
                    rm -rf "$tmp"; release_lock; return 1
                fi
            fi
        done < "$tmp/commits"
        if [ "$conflict" = "1" ]; then
            rm -rf "$tmp"; release_lock; return 1
        fi
        if [ -z "$(ls -A "$stage/set" 2>/dev/null)" ]; then
            APPLY_CHANGED=0
            APPLY_ADDED=$new_count
            APPLY_UNCHANGED=$unchanged_count
            break
        fi
        local tree new
        tree=$(build_notes_tree "$repo" "$old" "$stage") || { rm -rf "$tmp"; release_lock; return 1; }
        new=$(new_notes_commit "$repo" "$tree" "gascity notes: update $ref" "$old") || { rm -rf "$tmp"; release_lock; return 1; }
        if cas_update_ref "$repo" "$ref" "$new" "$old" "gascity notes: update $ref"; then
            APPLY_CHANGED=1
            APPLY_ADDED=$new_count
            APPLY_UNCHANGED=$unchanged_count
            break
        fi
        attempt=$((attempt + 1))
        sleep 0.02 2>/dev/null || sleep 1
    done
    if [ "$attempt" -gt "$max_attempts" ]; then
        err "could not update $ref after $max_attempts attempts"
        rm -rf "$tmp"; release_lock; return 1
    fi
    # Summaries are derived only from shareable events. Regenerate affected
    # commit summaries after the events ref is durable; a crash before this
    # point is repaired by `gc notes rebuild`.
    if [ "$ref" = "$EVENTS_REF" ] && [ -s "$tmp/commits" ]; then
        if ! update_summary_ref_for_commits "$repo" "$common" "$tmp/commits" 0; then
            err "events updated, but summaries could not be regenerated; run 'gc notes rebuild --apply'"
            rm -rf "$tmp"; release_lock; return 1
        fi
    fi
    rm -rf "$tmp"
    release_lock
    return 0
}

# --- local configuration ---------------------------------------------------

config_file_for() {
    printf '%s/gascity-notes/config.json\n' "$1"
}

load_config() {
    # load_config COMMON_DIR -> sets CFG_PROJECT CFG_STORE CFG_REMOTE
    local common="$1" file
    file=$(config_file_for "$common")
    if [ ! -f "$file" ]; then
        err "git-notes is not initialized for this repository; run 'gc notes init --project <id> --store <id>'"
        return 1
    fi
    if ! jq -e 'type == "object" and .v == 1 and (.project|type=="string") and (.store|type=="string")' "$file" >/dev/null 2>&1; then
        err "invalid git-notes config: $file"
        return 1
    fi
    CFG_PROJECT=$(jq -r '.project' "$file")
    CFG_STORE=$(jq -r '.store' "$file")
    CFG_REMOTE=$(jq -r '.remote // ""' "$file")
    validate_ident "$CFG_PROJECT" "project" || return 1
    validate_ident "$CFG_STORE" "store" || return 1
    if [ -n "$CFG_REMOTE" ]; then
        case "$CFG_REMOTE" in
            *[!A-Za-z0-9._-]*|.*) err "invalid configured remote name: $CFG_REMOTE"; return 1 ;;
        esac
    fi
    return 0
}

write_config() {
    # write_config COMMON PROJECT STORE REMOTE FORCE
    local common="$1" project="$2" store="$3" remote="$4" force="${5:-0}"
    local file tmp
    validate_ident "$project" "project" || return 1
    validate_ident "$store" "store" || return 1
    if [ -n "$remote" ]; then
        case "$remote" in
            *[!A-Za-z0-9._-]*|.*) err "invalid remote name: $remote"; return 1 ;;
        esac
    fi
    file=$(config_file_for "$common")
    if [ -f "$file" ] && [ "$force" != "1" ]; then
        if jq -e --arg p "$project" --arg s "$store" --arg r "$remote" \
            '.project == $p and .store == $s and (.remote // "") == $r' "$file" >/dev/null 2>&1; then
            return 0
        fi
        err "config already exists with different values: $file (use --force to replace)"
        return 1
    fi
    mkdir -p "$common/gascity-notes" || return 1
    tmp=$(mktemp "${TMPDIR:-/tmp}/git-notes-config.XXXXXX") || return 1
    jq -cn --arg p "$project" --arg s "$store" --arg r "$remote" \
        '{v:1,project:$p,store:$s} + (if $r != "" then {remote:$r} else {} end)' > "$tmp" || { rm -f "$tmp"; return 1; }
    mv "$tmp" "$file" || { rm -f "$tmp"; return 1; }
    return 0
}

# --- repo/rig/bead context -------------------------------------------------

CTX_REPO=""
CTX_COMMON=""
CTX_RIG=""
CTX_RIG_PREFIX=""
CTX_RIG_HQ=""
CTX_RIG_SUSPENDED=""
CTX_CITY=""
CTX_CONFIG=""
CITY_RIGS_JSON=""

gc_bin() {
    if [ -n "${GC_BIN:-}" ] && [ -x "${GC_BIN:-}" ]; then
        printf '%s\n' "$GC_BIN"
    elif command -v gc >/dev/null 2>&1; then
        command -v gc
    else
        return 1
    fi
}

LOADED_CITY_RIGS_CITY=""
load_city_rigs() {
    local city="$1" gc
    [ -n "$city" ] || { CITY_RIGS_JSON=""; return 0; }
    if [ -n "$CITY_RIGS_JSON" ] && [ "$LOADED_CITY_RIGS_CITY" = "$city" ]; then
        return 0
    fi
    CITY_RIGS_JSON=""
    LOADED_CITY_RIGS_CITY="$city"
    gc=$(gc_bin) || return 0
    CITY_RIGS_JSON=$("$gc" --city "$city" rig list --json 2>/dev/null) || CITY_RIGS_JSON=""
    if [ -n "$CITY_RIGS_JSON" ] && ! printf '%s' "$CITY_RIGS_JSON" | jq -e '.rigs | type == "array"' >/dev/null 2>&1; then
        CITY_RIGS_JSON=""
    fi
}

rig_field() {
    # rig_field RIG_NAME FIELD
    [ -n "$CITY_RIGS_JSON" ] || return 1
    printf '%s' "$CITY_RIGS_JSON" | jq -r --arg n "$1" --arg f "$2" \
        '(.rigs // [])[] | select(.name == $n) | .[$f] // ""' 2>/dev/null | head -n 1
}

rig_exists() {
    [ -n "$CITY_RIGS_JSON" ] || return 1
    printf '%s' "$CITY_RIGS_JSON" | jq -e --arg n "$1" '(.rigs // [])[] | select(.name == $n)' >/dev/null 2>&1
}

rig_name_for_common() {
    # rig_name_for_common COMMON_DIR -> prints matching rig name
    [ -n "$CITY_RIGS_JSON" ] || return 0
    local name path common
    while IFS=$'\t' read -r name path; do
        [ -n "$name" ] && [ -n "$path" ] || continue
        [ -d "$path" ] || continue
        common=$(git_common_dir "$path" 2>/dev/null || true)
        if [ -n "$common" ] && [ "$common" = "$1" ]; then
            printf '%s\n' "$name"
            return 0
        fi
    done <<EOF
$(printf '%s' "$CITY_RIGS_JSON" | jq -r '(.rigs // [])[] | [.name, (.path // "")] | @tsv' 2>/dev/null)
EOF
    return 0
}

resolve_repo_context() {
    # resolve_repo_context [RIG] [CITY] [IGNORE_MISMATCH]
    local want_rig="${1:-}" want_city="${2:-}" ignore_mismatch="${3:-0}"
    local cwd_top cwd_common city gc rpath rcommon rname work_top
    cwd_top=$(git rev-parse --show-toplevel 2>/dev/null || true)
    cwd_common=""
    if [ -n "$cwd_top" ]; then
        cwd_common=$(git_common_dir "$cwd_top" 2>/dev/null || true)
    fi
    city="$want_city"
    if [ -z "$city" ]; then
        if [ -n "${GC_CITY_PATH:-}" ]; then
            city="$GC_CITY_PATH"
        elif [ -n "${GC_CITY:-}" ]; then
            city="$GC_CITY"
        fi
    fi
    CTX_CITY="$city"
    load_city_rigs "$city"
    rname="$want_rig"
    if [ -z "$rname" ] && [ -n "${GC_RIG:-}" ]; then
        rname="$GC_RIG"
    fi
    if [ -n "$want_rig" ] && [ -n "$city" ] && [ -n "$CITY_RIGS_JSON" ]; then
        rig_exists "$want_rig" || { err "unknown rig: $want_rig"; return 2; }
    fi
    if [ -z "$rname" ] && [ -n "$cwd_common" ]; then
        rname=$(rig_name_for_common "$cwd_common" || true)
    fi
    if [ -n "$rname" ]; then
        if [ -n "$CITY_RIGS_JSON" ] && rig_exists "$rname"; then
            rpath=$(rig_field "$rname" path)
            CTX_RIG_PREFIX=$(rig_field "$rname" prefix)
            CTX_RIG_HQ=$(rig_field "$rname" hq)
            CTX_RIG_SUSPENDED=$(rig_field "$rname" suspended)
            # In a Kubernetes session the rig path is a placeholder with only
            # store identity; the checkout is the session's work directory.
            if [ "$rname" = "${GC_RIG:-}" ] && [ -n "${GC_DIR:-}" ] && ! git_common_dir "$rpath" >/dev/null 2>&1; then
                work_top=$(git -C "$GC_DIR" rev-parse --show-toplevel 2>/dev/null || true)
                [ -z "$work_top" ] || rpath="$work_top"
            fi
            if [ -n "$rpath" ] && [ -d "$rpath" ]; then
                rcommon=$(git_common_dir "$rpath" 2>/dev/null || true)
                if [ -n "$cwd_common" ] && [ -n "$rcommon" ] && [ "$cwd_common" != "$rcommon" ] && [ "$ignore_mismatch" != "1" ]; then
                    err "mismatched repository and rig: cwd is $cwd_top but --rig $rname is $rpath"
                    return 2
                fi
                if [ -n "$cwd_common" ] && [ -n "$rcommon" ] && [ "$cwd_common" = "$rcommon" ]; then
                    CTX_REPO="$cwd_top"
                else
                    CTX_REPO="$rpath"
                fi
            elif [ -n "$cwd_common" ]; then
                CTX_REPO="$cwd_top"
            else
                err "rig $rname has no usable repository path: $rpath"
                return 2
            fi
        elif [ -n "$want_rig" ]; then
            if [ -z "$city" ]; then
                err "--rig requires a city context (GC_CITY_PATH or --city) to resolve rig names"
                return 2
            fi
            err "unknown rig: $want_rig"
            return 2
        else
            # GC_RIG set but no city rig list; fall back to cwd.
            [ -n "$cwd_top" ] || { err "cannot resolve repository for rig $rname"; return 2; }
            CTX_REPO="$cwd_top"
        fi
    else
        [ -n "$cwd_top" ] || { err "not inside a git repository; run from a repo or pass --rig <name>"; return 2; }
        CTX_REPO="$cwd_top"
    fi
    CTX_RIG="$rname"
    CTX_COMMON=$(git_common_dir "$CTX_REPO") || { err "cannot resolve git common directory for $CTX_REPO"; return 2; }
    CTX_CONFIG=$(config_file_for "$CTX_COMMON")
    return 0
}

resolve_context() {
    resolve_repo_context "$@" || exit "$EXIT_INVALID"
}

use_gc_store() {
    gc_bin >/dev/null 2>&1
}

gc_bd_run() {
    if [ -n "$CTX_CITY" ]; then
        if [ -n "$CTX_RIG" ] && [ "$CTX_RIG_HQ" != "true" ]; then
            gc --city "$CTX_CITY" bd --rig "$CTX_RIG" "$@"
        else
            gc --city "$CTX_CITY" bd "$@"
        fi
    else
        if [ -n "$CTX_RIG" ] && [ "$CTX_RIG_HQ" != "true" ]; then
            gc bd --rig "$CTX_RIG" "$@"
        else
            gc bd "$@"
        fi
    fi
}

BEAD_ERR=""
bead_query_show() {
    # bead_query_show BEAD_ID -> sets BEAD_JSON; returns 0 found, 10 missing, 3 unavailable/failure
    local id="$1" out err rc normalized
    BEAD_ERR=""
    out=$(mktemp "${TMPDIR:-/tmp}/git-notes-bead.XXXXXX") || return 3
    err=$(mktemp "${TMPDIR:-/tmp}/git-notes-beaderr.XXXXXX") || { rm -f "$out"; return 3; }
    if use_gc_store; then
        if gc_bd_run show "$id" --json --readonly > "$out" 2> "$err"; then rc=0; else rc=$?; fi
    else
        BEAD_ERR="bead store unavailable: gc CLI not found in PATH"
        rm -f "$out" "$err"
        return 3
    fi
    if [ "$rc" -ne 0 ]; then
        # Beads reports a missing record with exit 1 and a JSON error object.
        if jq -e 'type == "object" and (.error | type == "string")' "$out" >/dev/null 2>&1; then
            local e
            e=$(jq -r '.error' "$out")
            case "$e" in
                *"no issues found"*|*"not found"*|*"not exist"*)
                    BEAD_ERR="bead not found: $id"
                    rm -f "$out" "$err"
                    return 10
                    ;;
                *)
                    BEAD_ERR="bead query failed: $e"
                    rm -f "$out" "$err"
                    return 3
                    ;;
            esac
        fi
        BEAD_ERR="bead query failed (exit $rc): $(head -c 400 "$err" | tr '\n' ' ')"
        rm -f "$out" "$err"
        return 3
    fi
    if jq -e 'type == "object" and has("error")' "$out" >/dev/null 2>&1; then
        local e
        e=$(jq -r '.error' "$out")
        case "$e" in
            *"no issues found"*|*"not found"*|*"not exist"*)
                BEAD_ERR="bead not found: $id"
                rm -f "$out" "$err"
                return 10
                ;;
            *)
                BEAD_ERR="bead query failed: $e"
                rm -f "$out" "$err"
                return 3
                ;;
        esac
    fi
    normalized=$(jq -c 'if type == "array" then (if length == 0 then null else .[0] end) else . end' "$out" 2>/dev/null || true)
    rm -f "$out" "$err"
    if [ -z "$normalized" ] || [ "$normalized" = "null" ]; then
        BEAD_ERR="bead not found: $id"
        return 10
    fi
    BEAD_JSON="$normalized"
    return 0
}

bead_query_list() {
    # bead_query_list -> stdout JSON array of beads; returns 0 or 3
    local out err rc
    BEAD_ERR=""
    out=$(mktemp "${TMPDIR:-/tmp}/git-notes-beadlist.XXXXXX") || return 3
    err=$(mktemp "${TMPDIR:-/tmp}/git-notes-beadlisterr.XXXXXX") || { rm -f "$out"; return 3; }
    if use_gc_store; then
        if gc_bd_run list --all --json --limit 0 --readonly > "$out" 2> "$err"; then rc=0; else rc=$?; fi
    else
        BEAD_ERR="bead store unavailable: gc CLI not found in PATH"
        rm -f "$out" "$err"
        return 3
    fi
    if [ "$rc" -ne 0 ]; then
        BEAD_ERR="bead list failed (exit $rc): $(head -c 400 "$err" | tr '\n' ' ')"
        rm -f "$out" "$err"
        return 3
    fi
    if ! jq -e 'type == "array"' "$out" >/dev/null 2>&1; then
        BEAD_ERR="bead list returned non-array JSON"
        rm -f "$out" "$err"
        return 3
    fi
    jq -c '.' "$out"
    rm -f "$out" "$err"
    return 0
}

# --- safe display ----------------------------------------------------------

sanitize_display() {
    # Sanitize untrusted text for single-line terminal display.
    printf '%s' "$1" | jq -R -r 'gsub("[\u0000-\u001f\u007f-\u009f]"; " ") | gsub(" +"; " ")' 2>/dev/null || printf '%s' "$1"
}

json_output() {
    printf '%s\n' "$1"
}
