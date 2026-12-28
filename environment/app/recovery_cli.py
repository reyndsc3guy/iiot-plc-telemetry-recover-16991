"""Cold recovery replay for buffered telemetry logs.

Replays a buffered frame log through the ingestor into the checkpoint
store and reports conservation metrics. Recovery is only trustworthy
when the replay is idempotent: running it twice over the same log must
leave stored totals and aggregates unchanged.
"""

import json
import sys
import time

from checkpoint_repo import CheckpointRepo
from ingestor import Ingestor


def replay_log(frames, ingestor=None, repo=None):
    """Replay frames and return a metrics dict with conservation data."""
    started = time.perf_counter()
    ing = ingestor if ingestor is not None else Ingestor()
    store = repo if repo is not None else CheckpointRepo()
    result = ing.ingest_batch(frames)
    inserted, repo_duplicates = store.upsert_frames(result.accepted)
    elapsed = time.perf_counter() - started
    return {
        "input_total": len(frames),
        "accepted": len(result.accepted),
        "dead_lettered": len(result.dead_letter),
        "duplicates": result.duplicates + repo_duplicates,
        "inserted": inserted,
        "late_accepted": result.late_accepted,
        "total_stored": store.total_count(),
        "aggregates": store.aggregates(),
        "elapsed_s": round(elapsed, 6),
        "conservation_ok": (
            len(result.accepted) + len(result.dead_letter) + result.duplicates
            == len(frames)
        ),
    }


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("usage: recovery_cli.py <frames.jsonl>", file=sys.stderr)
        return 2
    frames = []
    with open(args[0], "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                frames.append(json.loads(line))
    print(json.dumps(replay_log(frames), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
