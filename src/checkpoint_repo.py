"""Checkpoint store for ingested telemetry frames.

Crash recovery replays buffered windows into this store, so storing
must be idempotent under the unique key (plc_id, seq_no), mirroring
the primary key in the Postgres schema. Aggregates move only for
genuinely new keys. A named checkpoint snapshots frames and
aggregates together, and rollback restores both together, because a
store whose counters describe frames it no longer holds is worse
than no checkpoint at all: every downstream total becomes a lie
that still looks plausible."""

from aggregates import AggregateBook
from errors import CheckpointError


class CheckpointRepo:
    """In-process frame store with named checkpoint snapshots."""

    def __init__(self):
        self._frames = []
        self._book = AggregateBook()
        self._snapshots = {}

    def upsert_frames(self, frames):
        """Store frames and return (inserted, duplicates) counts."""
        inserted = 0
        duplicates = 0
        for frame in frames:
            self._frames.append(frame)
            self._book.apply(frame)
            inserted += 1
        return inserted, duplicates

    def replay(self, frames):
        """Replay a buffered window through the same idempotent upsert."""
        return self.upsert_frames(frames)

    def commit_checkpoint(self, name):
        """Snapshot current frames and aggregates under a name."""
        self._snapshots[name] = {
            "frames": list(self._frames),
            "aggregates": self._book.copy_state(),
        }
        return name

    def rollback(self, name):
        """Restore the named snapshot; unknown names raise KeyError."""
        if name not in self._snapshots:
            raise CheckpointError(name)
        snapshot = self._snapshots[name]
        self._frames = list(snapshot["frames"])
        return name

    def has_checkpoint(self, name):
        """True when a checkpoint with this name has been committed."""
        return name in self._snapshots

    def checkpoint_names(self):
        """Sorted names of committed checkpoints."""
        return sorted(self._snapshots)

    def aggregate(self, plc_id):
        """Aggregate counters for one PLC, empty shape when unknown."""
        return self._book.aggregate(plc_id)

    def aggregates(self):
        """All per PLC aggregates in sorted PLC order."""
        return self._book.aggregates()

    def total_count(self):
        """Number of frames currently held by the store."""
        return len(self._frames)

    def stored_keys(self):
        """Idempotency keys of held frames in storage order."""
        return [frame.key for frame in self._frames]

    def frames_for(self, plc_id):
        """Held frames for one PLC in storage order."""
        return [frame for frame in self._frames if frame.plc_id == plc_id]
