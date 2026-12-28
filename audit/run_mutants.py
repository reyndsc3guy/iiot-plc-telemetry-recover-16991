"""Semantic mutation testing against the repaired code.

Each mutant is one small meaning-changing edit applied to a fresh
temporary copy with the reference repair in place. A mutant is killed
when the behavior suite fails. The report records every mutant with
its file, kill status and measured duration.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = "environment/app/"

MUTANTS = [
    ("register_max_lowered", APP + "frame_parser.py",
     "REGISTER_MAX = 9999", "REGISTER_MAX = 9998"),
    ("register_min_raised", APP + "frame_parser.py",
     "REGISTER_MIN = 0", "REGISTER_MIN = 1"),
    ("value_max_lowered", APP + "frame_parser.py",
     "VALUE_MAX = 1000.0", "VALUE_MAX = 999.0"),
    ("value_min_raised", APP + "frame_parser.py",
     "VALUE_MIN = -1000.0", "VALUE_MIN = -999.0"),
    ("crc_mask_narrowed", APP + "frame_parser.py",
     "& 0xFFFF", "& 0xFFFE"),
    ("missing_field_code_swapped", APP + "frame_parser.py",
     'raise FrameError("MISSING_FIELD", "missing field: %s" % field)',
     'raise FrameError("BAD_VALUE", "missing field: %s" % field)'),
    ("negative_seq_allowed", APP + "frame_parser.py",
     "or seq_no < 0", "or seq_no < -1"),
    ("watermark_edge_exclusive", APP + "ingestor.py",
     "frame.ts < batch_max_ts - self.watermark_seconds",
     "frame.ts <= batch_max_ts - self.watermark_seconds"),
    ("duplicate_count_frozen", APP + "ingestor.py",
     "duplicates += 1", "duplicates += 0"),
    ("dead_letter_code_erased", APP + "ingestor.py",
     '"code": exc.code', '"code": "UNKNOWN"'),
    ("ingestor_dedupe_disabled", APP + "ingestor.py",
     "if key in self._seen:", "if False:"),
    ("reorder_descending", APP + "ingestor.py",
     "heapq.heappush(heap, (frame.plc_id, frame.seq_no, counter, frame))",
     "heapq.heappush(heap, (frame.plc_id, -frame.seq_no, counter, frame))"),
    ("default_watermark_zero", APP + "ingestor.py",
     "def __init__(self, watermark_seconds=5.0):",
     "def __init__(self, watermark_seconds=0.0):"),
    ("late_count_frozen", APP + "ingestor.py",
     "late_accepted += 1", "late_accepted += 0"),
    ("repo_dedupe_disabled", APP + "checkpoint_repo.py",
     "if key in self._frames:", "if False:"),
    ("aggregate_count_doubled", APP + "checkpoint_repo.py",
     'agg["count"] += 1', 'agg["count"] += 2'),
    ("aggregate_sum_subtracted", APP + "checkpoint_repo.py",
     'agg["sum_value"] += frame.value', 'agg["sum_value"] -= frame.value'),
    ("max_seq_inverted", APP + "checkpoint_repo.py",
     'if frame.seq_no > agg["max_seq"]:', 'if frame.seq_no < agg["max_seq"]:'),
    ("rollback_aggregates_kept", APP + "checkpoint_repo.py",
     "self._agg = {plc: dict(values) for plc, values in agg.items()}",
     "pass"),
    ("repo_duplicate_count_frozen", APP + "checkpoint_repo.py",
     "duplicates += 1", "duplicates += 0"),
    ("unknown_plc_count_one", APP + "checkpoint_repo.py",
     'return {"count": 0, "sum_value": 0.0, "max_seq": -1}',
     'return {"count": 1, "sum_value": 0.0, "max_seq": -1}'),
    ("alarm_start_shifted", APP + "alarm_engine.py",
     "bisect.bisect_left(entries, (float(start),))",
     "bisect.bisect_left(entries, (float(start) + 1,))"),
    ("alarm_end_shifted", APP + "alarm_engine.py",
     "bisect.bisect_right(entries, (float(end), chr(0x10FFFF)))",
     "bisect.bisect_right(entries, (float(end) - 1, chr(0x10FFFF)))"),
    ("threshold_equality_ignored", APP + "alarm_engine.py",
     "if value >= threshold:", "if value > threshold:"),
    ("alarm_dedupe_disabled", APP + "alarm_engine.py",
     "if key in self._keys:", "if False:"),
    ("alarm_index_unsorted", APP + "alarm_engine.py",
     "bisect.insort(entries, (float(ts), code, severity))",
     "entries.append((float(ts), code, severity))"),
    ("alarm_plc_isolation_broken", APP + "alarm_engine.py",
     "entries = self._by_plc.get(plc_id, [])",
     'entries = self._by_plc.get(plc_id + "x", [])'),
    ("conservation_inverted", APP + "recovery_cli.py",
     "== len(frames)", "!= len(frames)"),
    ("dead_letter_count_inflated", APP + "recovery_cli.py",
     '"dead_lettered": len(result.dead_letter),',
     '"dead_lettered": len(result.dead_letter) + 1,'),
    ("inserted_count_inflated", APP + "recovery_cli.py",
     '"inserted": inserted,', '"inserted": inserted + 1,'),
]


def run_mutant(name, rel_path, old, new):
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
            raise RuntimeError("reference patch failed for mutant " + name)
        target = os.path.join(tmp, rel_path)
        with open(target, "r", encoding="utf-8") as handle:
            source = handle.read()
        if source.count(old) != 1:
            raise RuntimeError("mutant anchor not unique: " + name)
        with open(target, "w", encoding="utf-8") as handle:
            handle.write(source.replace(old, new))
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests",
             "-p", "test_outputs.py"],
            cwd=tmp, capture_output=True, text=True, timeout=180,
        )
        return {
            "name": name,
            "file": rel_path,
            "killed": proc.returncode != 0,
            "exit_code": proc.returncode,
            "duration_ms": int((time.perf_counter() - started) * 1000),
        }


def main():
    started = time.perf_counter()
    results = [run_mutant(*mutant) for mutant in MUTANTS]
    killed = sum(1 for result in results if result["killed"])
    report = {
        "total_mutants": len(results),
        "killed": killed,
        "survived": [r["name"] for r in results if not r["killed"]],
        "kill_rate": round(killed / len(results), 4) if results else 0.0,
        "total_duration_ms": int((time.perf_counter() - started) * 1000),
        "mutants": results,
    }
    with open(os.path.join(REPO, "audit", "mutation_report.json"), "w",
              encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print(
        "mutants: %d/%d killed, kill_rate=%.4f, total_duration_ms=%d"
        % (killed, len(results), report["kill_rate"], report["total_duration_ms"])
    )
    return 0 if report["kill_rate"] >= 0.85 else 1


if __name__ == "__main__":
    raise SystemExit(main())
