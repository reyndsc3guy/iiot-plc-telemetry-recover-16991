#!/usr/bin/env python3
"""Mutation testing against the reference implementation.

The script copies src, tests and fixtures into a temporary tree,
applies solution/reference.patch, then introduces one small semantic
mutation at a time and runs the test classes that guard that
behavior. A mutant is killed when the suite exits nonzero. The
repository tree itself is never modified. Use --out to write the
JSON report to a chosen path; by default it only prints."""

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
REORDER = "tests.test_outputs.TestReorder"
POISON = "tests.test_outputs.TestPoison"
PARSER = "tests.test_outputs.TestParserBoundaries"
CHECKPOINT = "tests.test_outputs.TestCheckpoint"
ALARM = "tests.test_outputs.TestAlarm"
RECOVERY = "tests.test_outputs.TestRecoverySeed"
PIPELINE = "tests.test_platform.TestPipeline"

MUTANTS = [
    ("ingestor.py", "duplicates += 1", "duplicates += 0", REORDER),
    ("ingestor.py", "accepted.sort(key=lambda frame: frame.sort_key())",
     "accepted.sort(key=lambda frame: frame.sort_key(), reverse=True)", REORDER),
    ("ingestor.py", "collector.add(raw, exc.code, exc.detail)", "pass", POISON),
    ("ingestor.py", "if frame.key in self._seen_keys:", "if False:", REORDER),
    ("ingestor.py", "late_accepted += 1", "late_accepted += 0", REORDER),
    ("ingestor.py", "self._seen_keys.add(frame.key)", "pass", REORDER),
    ("watermark.py",
     "return float(ts) < self._max_ts - self.watermark_seconds",
     "return float(ts) <= self._max_ts - self.watermark_seconds", REORDER),
    ("watermark.py",
     "return float(ts) < self._max_ts - self.watermark_seconds",
     "return float(ts) < self._max_ts + self.watermark_seconds", REORDER),
    ("watermark.py", "if self._max_ts is None or value > self._max_ts:",
     "if self._max_ts is None or value < self._max_ts:", REORDER),
    ("checkpoint_repo.py", "duplicates += 1", "duplicates += 0", CHECKPOINT),
    ("checkpoint_repo.py",
     "self._book.replace_state(snapshot[\"aggregates\"])", "pass", CHECKPOINT),
    ("checkpoint_repo.py", "self._book.apply(frame)", "pass", CHECKPOINT),
    ("checkpoint_repo.py", "if frame.key in self._frames_by_key:",
     "if False:", CHECKPOINT),
    ("checkpoint_repo.py", "return len(self._frames_by_key)",
     "return len(self._frames_by_key) + 1", CHECKPOINT),
    ("checkpoint_repo.py", "inserted += 1", "inserted += 2", CHECKPOINT),
    ("alarm_engine.py", "if value >= threshold:", "if value > threshold:",
     ALARM),
    ("alarm_engine.py", "if identity in self._seen:", "if False:", ALARM),
    ("alarm_engine.py", "low = bisect.bisect_left(keys, (float(start), \"\"))",
     "low = bisect.bisect_right(keys, (float(start), \"\\uffff\"))", ALARM),
    ("alarm_engine.py", "high = bisect.bisect_right(keys, (float(end), \"\\uffff\"))",
     "high = bisect.bisect_right(keys, (float(end), \"\"))", ALARM),
    ("alarm_engine.py",
     "rows.sort(key=lambda row: (row[\"ts\"], row[\"code\"]))",
     "rows.sort(key=lambda row: (row[\"ts\"], row[\"code\"]), reverse=True)",
     ALARM),
    ("alarm_engine.py", "bisect.insort(keys, (float(ts), code))", "pass",
     ALARM),
    ("validation.py", "REGISTER_MAX = 9999", "REGISTER_MAX = 9998", PARSER),
    ("validation.py", "VALUE_MAX = 1000.0", "VALUE_MAX = 999.0", PARSER),
    ("validation.py", "VALUE_MIN = -1000.0", "VALUE_MIN = -999.0", PARSER),
    ("crc_util.py", "CRC_MASK = 0xFFFF", "CRC_MASK = 0xFFFE", PARSER),
    ("crc_util.py", "VALUE_DECIMALS = 3", "VALUE_DECIMALS = 2", PARSER),
    ("validation.py",
     "raise FrameError(\"MISSING_FIELD\", \"missing field: %s\" % name)",
     "raise FrameError(\"BAD_VALUE\", \"missing field: %s\" % name)", PARSER),
    ("validation.py", "\"BAD_REGISTER\",", "\"BAD_VALUE\",", PARSER),
    ("validation.py", "if not is_integer(seq_no) or seq_no < 0:",
     "if not is_integer(seq_no) or seq_no <= 0:", PARSER),
    ("validation.py", "if not isinstance(plc_id, str) or not plc_id:",
     "if not isinstance(plc_id, str):", PARSER),
    ("validation.py",
     "return isinstance(raw, int) and not isinstance(raw, bool)",
     "return isinstance(raw, int)", PARSER),
    ("aggregates.py", "agg[\"count\"] += 1", "agg[\"count\"] += 2", CHECKPOINT),
    ("aggregates.py", "agg[\"sum_value\"] += frame.value",
     "agg[\"sum_value\"] -= frame.value", CHECKPOINT),
    ("aggregates.py", "EMPTY_AGGREGATE = {\"count\": 0, \"sum_value\": 0.0, \"max_seq\": -1}",
     "EMPTY_AGGREGATE = {\"count\": 0, \"sum_value\": 0.0, \"max_seq\": 0}",
     CHECKPOINT),
    ("frame_types.py",
     "return len(self.accepted) + len(self.dead_letter) + self.duplicates",
     "return len(self.accepted) + len(self.dead_letter)", REORDER),
    ("recovery_cli.py",
     "\"duplicates\": result.duplicates + repo_duplicates,",
     "\"duplicates\": result.duplicates,", RECOVERY),
    ("recovery_cli.py", "\"inserted\": inserted,", "\"inserted\": 0,", RECOVERY),
    ("recovery_cli.py", "\"accepted\": len(result.accepted),",
     "\"accepted\": len(result.accepted) - 1,", RECOVERY),
    ("pipeline.py", "\"total_stored\": self.repo.total_count(),",
     "\"total_stored\": self.repo.total_count() + 1,", PIPELINE),
    ("pipeline.py", "\"count\": len(rows)}", "\"count\": len(rows) + 1}",
     PIPELINE),
]


def run_mutants(root):
    work = pathlib.Path(tempfile.mkdtemp(prefix="mutants16991-"))
    try:
        for name in ("src", "tests", "fixtures"):
            shutil.copytree(root / name, work / name)
        patch = subprocess.run(
            ["patch", "-p1", "-s", "-i",
             str(root / "solution" / "reference.patch")],
            cwd=str(work), capture_output=True, text=True, timeout=60)
        if patch.returncode != 0:
            raise RuntimeError("reference patch failed: %s" % patch.stdout)
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONPATH"] = os.pathsep.join(
            [str(work / "src"), str(work / "fixtures"), str(work)])
        for key in ("PGHOST", "REDIS_HOST", "REQUIRE_LIVE_INFRA"):
            env.pop(key, None)
        results = []
        for index, (filename, old, new, test_class) in enumerate(MUTANTS, 1):
            path = work / "src" / filename
            original = path.read_text(encoding="utf-8")
            if old not in original:
                results.append({"id": index, "file": filename,
                                "mutation": old, "killed": False,
                                "error": "pattern not found"})
                continue
            path.write_text(original.replace(old, new, 1), encoding="utf-8")
            try:
                run = subprocess.run(
                    [sys.executable, "-B", "-m", "unittest", test_class],
                    cwd=str(work), env=env, capture_output=True, text=True,
                    timeout=180)
                killed = run.returncode != 0
            finally:
                path.write_text(original, encoding="utf-8")
            results.append({"id": index, "file": filename, "mutation": old,
                            "replacement": new, "test_class": test_class,
                            "killed": killed})
            print("mutant %d/%d %s killed=%s"
                  % (index, len(MUTANTS), filename, killed), flush=True)
        killed_total = sum(1 for item in results if item["killed"])
        return {
            "mutants_total": len(results),
            "mutants_killed": killed_total,
            "kill_rate": round(killed_total / len(results), 4) if results else 0,
            "survivors": [item for item in results if not item["killed"]],
            "results": results,
        }
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=None)
    parser.add_argument("--root", default=str(ROOT))
    args = parser.parse_args(argv)
    report = run_mutants(pathlib.Path(args.root).resolve())
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.out:
        pathlib.Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in
                      ("mutants_total", "mutants_killed", "kill_rate")},
                     sort_keys=True))
    return 0 if report["kill_rate"] >= 0.95 else 1


if __name__ == "__main__":
    sys.exit(main())
