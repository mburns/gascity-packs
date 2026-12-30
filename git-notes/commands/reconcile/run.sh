#!/bin/sh
set -eu
if [ -z "${GC_PACK_DIR:-}" ]; then
    GC_PACK_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd -P)
fi
exec "$GC_PACK_DIR/assets/scripts/git-notes" reconcile "$@"
