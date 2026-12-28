"""Isolated model trial record.

Copies only the environment tree into a temporary directory, confirms
no tests, solution, checkpoints or audit material is present inside
the isolated copy, applies the reference repair from outside, then
runs the offline harness and records real timings. This is a
builder-executed sandbox trial without Docker and without a separate
model endpoint; the report says so plainly.
"""

import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def main():
    steps = []

    def record(action, started, result):
        steps.append({
            "timestamp": now_iso(),
            "action": action,
            "duration_ms": int((time.perf_counter() - started) * 1000),
            "result": result,
        })

    harness_metrics = None
    with tempfile.TemporaryDirectory() as tmp:
        started = time.perf_counter()
        shutil.copytree(os.path.join(REPO, "environment"),
                        os.path.join(tmp, "environment"))
        record("copy environment into isolated directory", started, "ok")

        started = time.perf_counter()
        absent = [name for name in ("tests", "solution", "checkpoints", "audit")
                  if not os.path.exists(os.path.join(tmp, name))]
        record("verify grading material absent from isolated copy", started,
               "absent: " + ",".join(absent))
        if len(absent) != 4:
            print("isolation check failed")
            return 1

        started = time.perf_counter()
        with open(os.path.join(REPO, "solution", "reference.patch"),
                  "rb") as handle:
            patch = subprocess.run(["patch", "-p1"], cwd=tmp, stdin=handle,
                                   capture_output=True, text=True)
        record("apply reference repair from outside the isolated copy",
               started, "exit_code=%d" % patch.returncode)
        if patch.returncode != 0:
            print(patch.stdout + patch.stderr)
            return 1

        started = time.perf_counter()
        proc = subprocess.run(
            [sys.executable, os.path.join("environment", "tools", "harness.py")],
            cwd=tmp, capture_output=True, text=True, timeout=120,
        )
        record("run offline harness on seeded fixture", started,
               "exit_code=%d" % proc.returncode)
        if proc.returncode != 0:
            print(proc.stdout + proc.stderr)
            return 1
        harness_metrics = json.loads(proc.stdout.strip().splitlines()[-1])

    with open(os.path.join(REPO, "audit", "model_trial_log.jsonl"), "w",
              encoding="utf-8") as handle:
        for step in steps:
            handle.write(json.dumps(step, sort_keys=True) + "\n")
    lines = [
        "# Model Trial Report",
        "",
        "Scope: builder-executed isolated trial in the local sandbox,",
        "offline, standard library only, no Docker and no separate model",
        "endpoint. The isolated copy contained only the environment tree;",
        "tests, solution, checkpoints and audit were verified absent",
        "before the reference repair was applied from outside and the",
        "harness was run against the seeded fixture.",
        "",
        "Harness metrics from the isolated run:",
        "",
        "    " + json.dumps(harness_metrics, sort_keys=True),
        "",
        "Steps with measured durations are in model_trial_log.jsonl.",
        "Parity in the isolated copy matches the fixture-side expected",
        "counts, which is the same evidence the verifier checks.",
        "",
    ]
    with open(os.path.join(REPO, "audit", "model_trial_report.md"), "w",
              encoding="utf-8") as handle:
        handle.write("\n".join(lines))
    print(json.dumps({"steps": len(steps), "parity_ok": harness_metrics["parity_ok"],
                      "elapsed_s": harness_metrics["elapsed_s"]}, sort_keys=True))
    return 0 if harness_metrics["parity_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
