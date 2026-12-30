#!/usr/bin/env bash
# Order helper: request one bounded reconciliation pass across enabled rigs.
#
# Event and cooldown orders only request reconciliation; they never prove
# which commits a worker produced and never mutate Beads. Registered pairs are
# the sole source of commit/bead associations.
set -u

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PACK_DIR="${GC_PACK_DIR:-$(cd "$SCRIPT_DIR/../.." && pwd -P)}"

# Order dispatch runs from the city scope. Use the city path supplied by the
# controller when present; otherwise rely on the resolver's ambient city.
CITY="${GC_CITY_PATH:-${GC_CITY:-}}"

# Bounded pass; the scheduled order runs the same helper so a missed event,
# restart or late registration is eventually covered.
set -- reconcile --limit "${GC_NOTES_RECONCILE_LIMIT:-200}"
if [ -n "$CITY" ]; then
    set -- "$@" --city "$CITY"
fi

exec "$PACK_DIR/assets/scripts/git-notes" "$@"
