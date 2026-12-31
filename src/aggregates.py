"""Per PLC aggregate counters maintained beside stored frames.

Aggregates answer the questions operators ask first: how many
readings landed for this PLC, what do they sum to, and how far did
the sequence advance. The book updates incrementally as frames are
stored and can snapshot or restore its whole state, which is what
checkpoint rollback needs to move counters and frames together as
one atomic unit instead of letting them drift apart."""

import copy

EMPTY_AGGREGATE = {"count": 0, "sum_value": 0.0, "max_seq": -1}


class AggregateBook:
    """Incremental per PLC count, sum and maximum sequence tracker."""

    def __init__(self):
        self._agg = {}

    def apply(self, frame):
        """Fold one newly stored frame into its PLC aggregate."""
        agg = self._agg.setdefault(frame.plc_id, dict(EMPTY_AGGREGATE))
        agg["count"] += 1
        agg["sum_value"] += frame.value
        if frame.seq_no > agg["max_seq"]:
            agg["max_seq"] = frame.seq_no
        return dict(agg)

    def aggregate(self, plc_id):
        """Aggregate for one PLC; unknown PLCs report the empty shape."""
        agg = self._agg.get(plc_id)
        if agg is None:
            return dict(EMPTY_AGGREGATE)
        return dict(agg)

    def aggregates(self):
        """All aggregates keyed by PLC in sorted PLC order."""
        return {plc: dict(self._agg[plc]) for plc in sorted(self._agg)}

    def total_count(self):
        """Sum of stored frame counts across every PLC."""
        return sum(agg["count"] for agg in self._agg.values())

    def plc_ids(self):
        """Sorted PLC identifiers that have at least one stored frame."""
        return sorted(self._agg)

    def copy_state(self):
        """Deep copy of the book state for checkpoint snapshots."""
        return copy.deepcopy(self._agg)

    def replace_state(self, state):
        """Restore a state produced by copy_state, copying it again."""
        self._agg = copy.deepcopy(state)
        return self.aggregates()

    def rounded(self, places=3):
        """Aggregates with sums rounded for display and comparison."""
        result = {}
        for plc, agg in self.aggregates().items():
            result[plc] = {
                "count": agg["count"],
                "sum_value": round(agg["sum_value"], places),
                "max_seq": agg["max_seq"],
            }
        return result

    def clear(self):
        """Forget every aggregate, returning to the empty book."""
        self._agg = {}
