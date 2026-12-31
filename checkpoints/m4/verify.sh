#!/bin/sh
# Checkpoint M4: replay the milestone test classes against the
# reference implementation in a clean temporary copy. Suite output
# goes to a temporary file first so a nonzero exit code can never
# be swallowed by a pipeline; the summary prints afterwards.
set -u
export PYTHONDONTWRITEBYTECODE=1
root=$(CDPATH= cd -- "$(dirname "$0")/../.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT INT TERM
cp -r "$root/src" "$work/src"
cp -r "$root/tests" "$work/tests"
cp -r "$root/fixtures" "$work/fixtures"
cd "$work" || exit 1
if ! patch -p1 -s -i "$root/solution/reference.patch" > "$work/patch.log" 2>&1; then
  cat "$work/patch.log"
  echo "checkpoint M4 patch failed"
  exit 1
fi
PYTHONPATH="$work/src:$work/fixtures:$work" python3 -B -m unittest tests.test_outputs.TestAlarm tests.test_outputs.TestRecoverySeed > "$work/suite.log" 2>&1
status=$?
tail -n 5 "$work/suite.log"
if [ "$status" -ne 0 ]; then
  echo "checkpoint M4 failed with exit $status"
  exit 1
fi
echo "checkpoint M4 ok"
