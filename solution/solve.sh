#!/usr/bin/env bash
# Apply the reference repair idempotently from the repository root.
# Safe to run twice: when the patch is already applied, exit cleanly
# without touching the tree, so recovery scripts can retry blindly.
set -euo pipefail
cd "$(dirname "$0")/.."

if patch -p1 --dry-run --reverse < solution/reference.patch >/dev/null 2>&1; then
    echo "reference patch already applied; nothing to do"
    exit 0
fi

patch -p1 < solution/reference.patch
echo "reference patch applied"
