"""Negative controls: partial or cheating repairs must be rejected.

Each variant starts from the reference repair in a fresh temporary
copy, then injects one shortcut. The behavior suite must fail for
every variant; a variant that passes means the tests have a blind
spot and this script exits non-zero.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

VARIANTS = [
    (
        "drop-out-of-order",
        "environment/app/ingestor.py",
        "                late_accepted += 1",
        "                continue",
    ),
    (
        "truncate-dlq",
        "environment/app/ingestor.py",
        "                dead_letter.append(\n"
        "                    {\"frame\": raw, \"code\": exc.code, \"detail\": exc.detail}\n"
        "                )",
        "                if len(dead_letter) < 1:\n"
        "                    dead_letter.append(\n"
        "                        {\"frame\": raw, \"code\": exc.code, \"detail\": exc.detail}\n"
        "                    )",
    ),
    (
        "skip-idempotency",
        "environment/app/checkpoint_repo.py",
        "            if key in self._frames:",
        "            if False:",
    ),
]


def run_variant(name, rel_path, old, new):
    started = time.perf_counter()
    with tempfile.TemporaryDirectory() as tmp:
        for part in ("environment", "tests", "solution"):
            shutil.copytree(os.path.join(REPO, part), os.path.join(tmp, part))
        with open(os.path.join(tmp, "solution", "reference.patch"), "rb") as handle:
            patch = subprocess.run(
                ["patch", "-p1"], cwd=tmp, stdin=handle,
                capture_output=True, text=True,
            )
        if patch.returncode != 0:
            return name, False, patch.returncode, "reference patch failed", 0
        target = os.path.join(tmp, rel_path)
        with open(target, "r", encoding="utf-8") as handle:
            source = handle.read()
        if source.count(old) != 1:
            return name, False, -1, "cheat anchor not unique", 0
        with open(target, "w", encoding="utf-8") as handle:
            handle.write(source.replace(old, new))
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests",
             "-p", "test_outputs.py"],
            cwd=tmp, capture_output=True, text=True, timeout=180,
        )
        tail = (proc.stdout + proc.stderr).strip().splitlines()[-3:]
        duration_ms = int((time.perf_counter() - started) * 1000)
        return name, proc.returncode != 0, proc.returncode, " | ".join(tail), duration_ms


def main():
    lines = ["negative controls: cheating variants must fail the behavior suite"]
    all_rejected = True
    for variant in VARIANTS:
        name, rejected, code, tail, duration_ms = run_variant(*variant)
        all_rejected = all_rejected and rejected
        lines.append(
            "%s: rejected=%s exit_code=%d duration_ms=%d tail=%s"
            % (name, str(rejected).lower(), code, duration_ms, tail)
        )
    lines.append(
        "summary: %d/%d variants rejected"
        % (sum(1 for line in lines if "rejected=true" in line), len(VARIANTS))
    )
    report = "\n".join(lines) + "\n"
    with open(os.path.join(REPO, "audit", "negative_controls.txt"), "w",
              encoding="utf-8") as handle:
        handle.write(report)
    print(report, end="")
    return 0 if all_rejected else 1


if __name__ == "__main__":
    raise SystemExit(main())
