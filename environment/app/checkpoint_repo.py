"""Checkpoint store for ingested frames.

Known fault mode in this baseline: frames are kept in an append-only
list with no unique (plc_id, seq_no) key, so replaying a checkpoint
window after a crash appends the same frames again and every aggregate
counter doubles. Rollback restores the frame list but not the
aggregates, so a rolled back store still reports inflated totals.
"""


class CheckpointRepo:
    """Append-only frame store with running aggregates."""

    def __init__(self):
        self._frames = []
        self._agg = {}
        self._snapshots = {}

    def upsert_frames(self, frames):
        inserted = 0
        duplicates = 0
        for frame in frames:
            self._frames.append(frame)
            inserted += 1
            agg = self._agg.setdefault(
                frame.plc_id, {"count": 0, "sum_value": 0.0, "max_seq": -1}
            )
            agg["count"] += 1
            agg["sum_value"] += frame.value
            if frame.seq_no > agg["max_seq"]:
                agg["max_seq"] = frame.seq_no
        return inserted, duplicates

    def replay(self, frames):
        return self.upsert_frames(frames)

    def commit_checkpoint(self, name):
        self._snapshots[name] = list(self._frames)
        return name

    def rollback(self, name):
        if name not in self._snapshots:
            raise KeyError("unknown checkpoint: %s" % name)
        self._frames = list(self._snapshots[name])

    def aggregate(self, plc_id):
        agg = self._agg.get(plc_id)
        if agg is None:
            return {"count": 0, "sum_value": 0.0, "max_seq": -1}
        return dict(agg)

    def aggregates(self):
        return {plc: dict(self._agg[plc]) for plc in sorted(self._agg)}

    def total_count(self):
        return len(self._frames)
