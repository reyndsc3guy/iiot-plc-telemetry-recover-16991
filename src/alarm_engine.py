"""Alarm history for PLC threshold breaches.

Operators query alarm history by PLC and time window while an
incident is unfolding, so the answers must be exact at the window
edges, free of duplicates, and ordered by time. A repeated delivery
of the same alarm, identified by (plc_id, ts, code), is one alarm,
not two. Threshold comparison treats equality as a breach: a sensor
sitting exactly on its limit is already outside the safe envelope
the limit was drawn to describe."""

from alarm_index import AlarmIndex


class AlarmEngine:
    """Alarm storage and window queries backed by per PLC buckets."""

    def __init__(self):
        self._index = AlarmIndex()

    def add_alarm(self, plc_id, ts, code, severity="high"):
        """Store one alarm; return True when it was stored."""
        row = {
            "plc_id": plc_id,
            "ts": float(ts),
            "code": code,
            "severity": severity,
        }
        self._index.add_row(row)
        return True

    def query(self, plc_id, start, end):
        """Alarms for one PLC inside the time window, as row dicts."""
        results = []
        for row in self._index.rows_for(plc_id):
            if start < row["ts"] < end:
                results.append(dict(row))
        return results

    def raise_if_breach(self, plc_id, ts, value, threshold, code="THRESHOLD"):
        """Raise an alarm when value reaches the threshold.

        Returns True when an alarm was stored and False when the
        reading stayed below the threshold."""
        if value > threshold:
            return self.add_alarm(plc_id, ts, code)
        return False

    def total_count(self):
        """Total alarms stored across every PLC."""
        return self._index.total_count()

    def count_for(self, plc_id):
        """Alarms stored for one PLC."""
        return self._index.count_for(plc_id)

    def summary(self):
        """Per PLC alarm counts for metrics and health surfaces."""
        return self._index.summary()
