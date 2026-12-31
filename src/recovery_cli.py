"""Cold recovery replay for buffered telemetry logs.

After a crash the gateway replays its buffered window through the
ingestor into the checkpoint store and reports conservation metrics.
Recovery is only trustworthy when replay is idempotent: running the
same log twice must insert nothing the second time and leave every
aggregate unchanged. The returned mapping is the contract surface
operators and tests reconcile against, so its field set is stable:
input_total, accepted, dead_lettered, duplicates, inserted,
late_accepted, total_stored, aggregates, elapsed_s and
conservation_ok."""

import sys
import time

from checkpoint_repo import CheckpointRepo
from dead_letter import DeadLetterCollector
from fixture_loader import load_jsonl_frames
from ingestor import Ingestor
from serialization import canonical_dumps


def replay_log(frames, ingestor=None, repo=None):
    """Replay frames and return the conservation metrics mapping.

    Callers may inject a long lived ingestor and repository to model
    repeated recovery passes inside one process. Without injection a
    fresh pair models a cold start. Duplicates reported here combine
    ingestor level repeats with store level repeats, so the number
    always explains every valid frame that was not inserted."""
    frames = list(frames)
    started = time.perf_counter()
    ing = ingestor if ingestor is not None else Ingestor()
    store = repo if repo is not None else CheckpointRepo()
    result = ing.ingest_batch(frames)
    inserted, repo_duplicates = store.upsert_frames(result.accepted)
    collector = DeadLetterCollector()
    collector.extend(result.dead_letter)
    elapsed = time.perf_counter() - started
    return {
        "input_total": len(frames),
        "accepted": len(result.accepted),
        "dead_lettered": len(collector),
        "duplicates": result.duplicates + repo_duplicates,
        "inserted": inserted,
        "late_accepted": result.late_accepted,
        "total_stored": store.total_count(),
        "aggregates": store.aggregates(),
        "elapsed_s": round(elapsed, 6),
        "conservation_ok": result.conservation_ok(len(frames)),
    }


def replay_file(path, ingestor=None, repo=None):
    """Replay a JSON lines buffered log from disk."""
    return replay_log(load_jsonl_frames(path), ingestor=ingestor, repo=repo)


def main(argv=None):
    """Command line form: replay one JSON lines file, print metrics."""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("usage: recovery_cli.py <frames.jsonl>", file=sys.stderr)
        return 2
    print(canonical_dumps(replay_file(args[0])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
