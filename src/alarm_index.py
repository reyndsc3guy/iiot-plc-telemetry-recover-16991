"""Per PLC storage buckets for alarm history.

Alarm history queries always name one PLC and a time window, mirroring
the (plc_id, ts) index in the Postgres schema. Bucketing rows by PLC
at insert time keeps a query for one line from wading through alarms
belonging to every other line on the gateway, which is what used to
hold the history lock long enough to stall ingestion during an
incident, exactly when operators were querying history hardest."""


class AlarmIndex:
    """Rows bucketed by PLC identifier in arrival order per bucket."""

    def __init__(self):
        self._buckets = {}

    def add_row(self, row):
        """Append one alarm row to its PLC bucket and return the row."""
        bucket = self._buckets.setdefault(row["plc_id"], [])
        bucket.append(dict(row))
        return dict(row)

    def rows_for(self, plc_id):
        """Copies of every row stored for one PLC, arrival order."""
        return [dict(row) for row in self._buckets.get(plc_id, [])]

    def plc_ids(self):
        """Sorted PLC identifiers that hold at least one alarm."""
        return sorted(self._buckets)

    def count_for(self, plc_id):
        """Number of alarm rows stored for one PLC."""
        return len(self._buckets.get(plc_id, []))

    def total_count(self):
        """Number of alarm rows stored across all PLCs."""
        return sum(len(bucket) for bucket in self._buckets.values())

    def clear_plc(self, plc_id):
        """Drop one PLC bucket and return how many rows it held."""
        return len(self._buckets.pop(plc_id, []))

    def clear(self):
        """Drop every bucket, returning to an empty index."""
        self._buckets = {}

    def summary(self):
        """Per PLC row counts for metrics and health reporting."""
        return {plc: len(self._buckets[plc]) for plc in sorted(self._buckets)}
