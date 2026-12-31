#!/usr/bin/env python3
"""Negative controls: prove the suite catches broken repairs.

Each control takes the reference implementation in a temporary tree
and breaks one invariant on purpose: dropping out-of-order frames,
letting poison abort the batch, duplicating checkpoint replay,
excluding alarm window edges, and counting duplicates as accepted.
Every control must make the relevant test class fail. A control that
passes means the suite has a blind spot, and this script exits
nonzero. The repository tree is never modified."""

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]

CONTROLS = [
    ("drop_out_of_order", "ingestor.py",
     "accepted.append(frame)",
     "accepted.append(frame) if frame.seq_no == max(\n"
     "                f.seq_no for f in accepted + [frame]\n"
     "                if f.plc_id == frame.plc_id) else None",
     "tests.test_outputs.TestReorder"),
    ("poison_aborts_batch", "ingestor.py",
     "collector.add(raw, exc.code, exc.detail)", "raise",
     "tests.test_outputs.TestPoison"),
    ("replay_duplicates", "checkpoint_repo.py",
     "if frame.key in self._frames_by_key:", "if False:",
     "tests.test_outputs.TestCheckpoint"),
    ("alarm_edges_excluded", "alarm_engine.py",
     "low = bisect.bisect_left(keys, (float(start), \"\"))",
     "low = bisect.bisect_right(keys, (float(start), \"\\uffff\"))",
     "tests.test_outputs.TestAlarm"),
    ("duplicates_accepted", "ingestor.py",
     "if frame.key in self._seen_keys:", "if False:",
     "tests.test_outputs.TestReorder"),
    ("threshold_equality_safe", "alarm_engine.py",
     "if value >= threshold:", "if value > threshold:",
     "tests.test_outputs.TestAlarm"),
]


def run_controls(root):
    work = pathlib.Path(tempfile.mkdtemp(prefix="negctl16991-"))
    try:
        for name in ("src", "tests", "fixtures"):
            shutil.copytree(root / name, work / name)
        patch = subprocess.run(
            ["patch", "-p1", "-s", "-i",
             str(root / "solution" / "reference.patch")],
            cwd=str(work), capture_output=True, text=True, timeout=60)
        if patch.returncode != 0:
            raise RuntimeError("reference patch failed")
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONPATH"] = os.pathsep.join(
            [str(work / "src"), str(work / "fixtures"), str(work)])
        for key in ("PGHOST", "REDIS_HOST", "REQUIRE_LIVE_INFRA"):
            env.pop(key, None)
        results = []
        for name, filename, old, new, test_class in CONTROLS:
            path = work / "src" / filename
            original = path.read_text(encoding="utf-8")
            assert old in original, (name, filename)
            path.write_text(original.replace(old, new, 1), encoding="utf-8")
            try:
                run = subprocess.run(
                    [sys.executable, "-B", "-m", "unittest", test_class],
                    cwd=str(work), env=env, capture_output=True, text=True,
                    timeout=180)
                caught = run.returncode != 0
            finally:
                path.write_text(original, encoding="utf-8")
            results.append({"control": name, "file": filename,
                            "test_class": test_class, "caught": caught})
            print("control %s caught=%s" % (name, caught), flush=True)
        return {"controls_total": len(results),
                "controls_caught": sum(1 for r in results if r["caught"]),
                "results": results}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=None)
    parser.add_argument("--root", default=str(ROOT))
    args = parser.parse_args(argv)
    report = run_controls(pathlib.Path(args.root).resolve())
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.out:
        pathlib.Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in
                      ("controls_total", "controls_caught")}, sort_keys=True))
    return 0 if report["controls_caught"] == report["controls_total"] else 1


if __name__ == "__main__":
    sys.exit(main())
