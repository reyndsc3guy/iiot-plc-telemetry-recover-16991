#!/usr/bin/env bash
# Full local verification. Runs every stage for real in temporary
# copies: baseline must fail, both repairs must pass, cheating
# variants must be rejected, mutants must be killed, milestones must
# replay, the isolated trial must reach parity and the compliance
# scan must be clean. Exits non-zero when any expectation is unmet.
# Containerized reproduction uses docker-compose.yml; this script is
# the offline sandbox path and claims no Docker timings.
set -u
cd "$(dirname "$0")/.."
REPO="$(pwd)"
FAILURES=0

note() { echo "[verify] $*"; }
fail() { echo "[verify] FAILED: $*"; FAILURES=$((FAILURES + 1)); }

run_suite() {
    # $1 label, $2 patch file or none, $3 expected pass or fail, $4 log
    local label="$1" patch_file="$2" expect="$3" log="$4"
    local tmp
    tmp="$(mktemp -d)"
    cp -r environment tests solution "$tmp/"
    {
        echo "stage: $label"
        echo "patch: $patch_file"
        echo "expectation: suite must $expect"
        if [ "$patch_file" != "none" ]; then
            (cd "$tmp" && patch -p1 < "solution/$patch_file")
            echo "patch_exit_code: $?"
        fi
        (cd "$tmp" && python3 -m unittest discover -s tests -v) 2>&1
        local code=$?
        echo "suite_exit_code: $code"
        if [ "$expect" = "pass" ] && [ "$code" -eq 0 ]; then
            echo "verdict: ok"
        elif [ "$expect" = "fail" ] && [ "$code" -ne 0 ]; then
            echo "verdict: ok"
        else
            echo "verdict: unexpected"
        fi
    } > "$log" 2>&1
    if grep -q "^verdict: ok" "$log"; then
        note "$label ok (log: $log)"
    else
        fail "$label expectation unmet (log: $log)"
    fi
    rm -rf "$tmp"
}

run_stage() {
    # $1 label, rest: command
    local label="$1"
    shift
    note "running $label"
    if "$@"; then
        note "$label ok"
    else
        fail "$label"
    fi
}

run_suite "nop baseline" none fail audit/nop_result.txt
run_suite "oracle reference" reference.patch pass audit/oracle_result.txt
run_suite "alt implementation" alt_impl.patch pass audit/alt_impl_result.txt

run_stage "negative controls" python3 audit/run_negative_controls.py
run_stage "mutation testing" python3 audit/run_mutants.py
run_stage "milestone verification" python3 audit/verify_milestones.py
run_stage "isolated model trial" python3 audit/run_model_trial.py
run_stage "compliance and SPDX scan" python3 audit/run_compliance.py

note "rebuilding audit/SHA256SUMS"
find . -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null
find . -type f \
    -not -path './.git/*' \
    -not -path '*/__pycache__/*' \
    -not -name '*.pyc' \
    -not -path './audit/SHA256SUMS' \
    -print0 | sort -z | xargs -0 sha256sum | sed 's|  \./|  |' > audit/SHA256SUMS
if sha256sum -c audit/SHA256SUMS > /tmp/sha256_check_16991.txt 2>&1; then
    note "sha256sum check ok ($(wc -l < audit/SHA256SUMS) files)"
else
    fail "sha256sum check"
    cat /tmp/sha256_check_16991.txt
fi

if [ "$FAILURES" -ne 0 ]; then
    echo "[verify] $FAILURES stage(s) failed"
    exit 1
fi
echo "[verify] all stages passed"
exit 0
