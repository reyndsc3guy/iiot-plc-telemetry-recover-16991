#!/usr/bin/env bash
# Apply a passing implementation to a pristine repository tree.
# Default applies solution/reference.patch. ALT=1 (or ALT_IMPL=1)
# applies solution/alt_impl.patch, a genuinely different
# architecture: history recomputed watermark, heap merge ordering,
# derived aggregates and scan based alarm deduplication.
# An optional first argument names the target repository root
# containing src. Reapplying an already applied patch is a no op,
# so recovery automation can retry without corrupting the tree.
# Exit codes are never swallowed by a pipeline.
set -euo pipefail
script_dir="$(cd "$(dirname "$0")" && pwd)"
repo_root="$(cd "${script_dir}/.." && pwd)"
if [ "${ALT:-0}" = "1" ] || [ "${ALT_IMPL:-0}" = "1" ]; then
  patch_file="${script_dir}/alt_impl.patch"
else
  patch_file="${script_dir}/reference.patch"
fi
target="${1:-${repo_root}}"
if [ ! -d "${target}/src" ]; then
  echo "target does not contain src: ${target}" >&2
  exit 1
fi
cd "${target}"
if patch -p1 --dry-run -R -i "${patch_file}" >/dev/null 2>&1; then
  echo "already applied ${patch_file}"
  exit 0
fi
patch -p1 -i "${patch_file}"
echo "applied ${patch_file} to ${target}"
