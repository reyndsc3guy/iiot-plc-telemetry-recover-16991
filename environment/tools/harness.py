"""Offline harness: ingest, checkpoint, replay and alarm probe.

Runs the full recovery path against the seeded fixture with the
standard library only and prints one JSON metrics object. Parity is
checked against the fixture-side expected summary, which is computed
without importing application logic.
"""

import json
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ENV = os.path.dirname(_HERE)
for _path in (os.path.join(_ENV, "app"), os.path.join(_ENV, "fixtures")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import seed_data  # noqa: E402
from alarm_engine import AlarmEngine  # noqa: E402
from checkpoint_repo import CheckpointRepo  # noqa: E402
from ingestor import Ingestor  # noqa: E402
from recovery_cli import replay_log  # noqa: E402


def run_harness():
    started = time.perf_counter()
    frames = seed_data.generate_frames()
    expected = seed_data.expected_summary()
    ingestor = Ingestor()
    repo = CheckpointRepo()
    first = replay_log(frames, ingestor=ingestor, repo=repo)
    repo.commit_checkpoint("after_first_pass")
    second = replay_log(frames, ingestor=ingestor, repo=repo)
    alarms = AlarmEngine()
    for seq in range(200):
        alarms.raise_if_breach("PLC-00", 1700000000.0 + seq, 90.0, 90.0)
    window = alarms.query("PLC-00", 1700000000.0, 1700000199.0)
    parity = (
        first["accepted"] == expected["valid"]
        and first["dead_lettered"] == expected["dead_lettered"]
        and first["total_stored"] == expected["valid"]
        and second["total_stored"] == expected["valid"]
        and second["inserted"] == 0
    )
    return {
        "seed": seed_data.SEED,
        "input_total": len(frames),
        "expected_valid": expected["valid"],
        "expected_dead_lettered": expected["dead_lettered"],
        "dead_by_code": expected["dead_by_code"],
        "first_pass": {k: first[k] for k in (
            "accepted", "dead_lettered", "duplicates", "inserted",
            "late_accepted", "total_stored", "conservation_ok")},
        "replay_pass": {k: second[k] for k in (
            "accepted", "dead_lettered", "duplicates", "inserted",
            "total_stored", "conservation_ok")},
        "alarm_window_count": len(window),
        "parity_ok": parity,
        "frames_sha256": expected["frames_sha256"],
        "elapsed_s": round(time.perf_counter() - started, 6),
    }


if __name__ == "__main__":
    print(json.dumps(run_harness(), sort_keys=True))
