"""Quarantine collection for poison telemetry frames.

A poison frame must be preserved with its diagnostic code so an
operator can replay it after a firmware fix, and it must never block
the healthy frames queued behind it. This collector owns the entry
shape shared by the ingestor result, the database dead letter table
and the HTTP response, so all three surfaces describe the same
quarantined frame in the same words."""

import copy


class DeadLetterCollector:
    """Ordered collection of quarantined raw frames with codes."""

    def __init__(self):
        self._entries = []

    def add(self, raw_frame, code, detail):
        """Quarantine one raw frame and return the stored entry."""
        entry = {
            "frame": copy.deepcopy(raw_frame),
            "code": code,
            "detail": str(detail),
        }
        self._entries.append(entry)
        return entry

    def extend(self, entries):
        """Adopt entries produced elsewhere, preserving their order."""
        for entry in entries:
            self.add(entry.get("frame"), entry.get("code", "UNKNOWN"),
                     entry.get("detail", ""))
        return len(self._entries)

    @property
    def entries(self):
        """A shallow copy of the entry list in arrival order."""
        return list(self._entries)

    def __len__(self):
        return len(self._entries)

    def by_code(self):
        """Histogram of diagnostic codes across quarantined frames."""
        counts = {}
        for entry in self._entries:
            counts[entry["code"]] = counts.get(entry["code"], 0) + 1
        return counts

    def codes(self):
        """Diagnostic codes in arrival order, duplicates included."""
        return [entry["code"] for entry in self._entries]

    def for_plc(self, plc_id):
        """Entries whose raw payload names the given PLC."""
        selected = []
        for entry in self._entries:
            frame = entry.get("frame")
            if isinstance(frame, dict) and frame.get("plc_id") == plc_id:
                selected.append(entry)
        return selected

    def summary(self):
        """Compact quarantine counters for logs and metrics."""
        return {"dead_lettered": len(self._entries), "by_code": self.by_code()}

    def clear(self):
        """Drop all entries after they have been persisted elsewhere."""
        self._entries = []
