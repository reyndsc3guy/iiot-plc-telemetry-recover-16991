"""Alarm history for PLC threshold breaches.

Known fault mode in this baseline: history queries scan every alarm,
use exclusive time bounds so alarms exactly on the window edge vanish,
and return duplicates in arrival order. On a busy gateway that scan
also holds the history lock long enough to stall ingestion.
"""


class AlarmEngine:
    """Flat alarm list with full-scan history queries."""

    def __init__(self):
        self._alarms = []

    def add_alarm(self, plc_id, ts, code, severity="high"):
        self._alarms.append(
            {"plc_id": plc_id, "ts": float(ts), "code": code, "severity": severity}
        )
        return True

    def query(self, plc_id, start, end):
        results = []
        for alarm in self._alarms:
            if alarm["plc_id"] != plc_id:
                continue
            if start < alarm["ts"] < end:
                results.append(dict(alarm))
        return results

    def raise_if_breach(self, plc_id, ts, value, threshold, code="THRESHOLD"):
        if value > threshold:
            return self.add_alarm(plc_id, ts, code)
        return False

    def total_count(self):
        return len(self._alarms)
