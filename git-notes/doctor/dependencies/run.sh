#!/bin/sh
# Pack doctor check: report missing git-notes runtime dependencies.
# Exit 0 = OK (first stdout line is the message), 1 = warning, 2 = error.
set -eu

missing=""
for cmd in git jq bash; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
        missing="$missing $cmd"
    fi
done

if [ -n "$missing" ]; then
    echo "git-notes dependencies missing:$missing"
    exit 2
fi

echo "git, jq and bash are available"
exit 0
