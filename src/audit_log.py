"""Bounded in-process audit trail for gateway operations.

Recovery decisions need a trail an operator can read after the fact:
which batches landed, which checkpoints moved, which alarms were
raised. The trail is a bounded ring so a long running gateway cannot
grow it without limit, and every event carries a monotonic sequence
number so gaps are visible instead of silent. Payloads are stored
as plain mappings ready for canonical JSON export."""

import copy
import threading
import time
from collections import deque


class AuditLog:
    """Thread safe bounded ring of operational events."""

    def __init__(self, capacity=512):
        if capacity <= 0:
            raise ValueError("capacity must be > 0")
        self.capacity = int(capacity)
        self._events = deque(maxlen=self.capacity)
        self._lock = threading.Lock()
        self._sequence = 0

    def record(self, event_type, payload=None):
        """Append one event and return the stored record."""
        with self._lock:
            self._sequence += 1
            record = {
                "seq": self._sequence,
                "type": str(event_type),
                "ts": time.time(),
                "payload": copy.deepcopy(payload or {}),
            }
            self._events.append(record)
            return copy.deepcopy(record)

    def tail(self, count=20):
        """Most recent events in chronological order."""
        with self._lock:
            events = list(self._events)
        if count <= 0:
            return []
        return copy.deepcopy(events[-count:])

    def by_type(self, event_type):
        """All retained events of one type in chronological order."""
        with self._lock:
            return copy.deepcopy(
                [event for event in self._events if event["type"] == event_type])

    def __len__(self):
        with self._lock:
            return len(self._events)

    def summary(self):
        """Event counts by type plus ring occupancy."""
        with self._lock:
            counts = {}
            for event in self._events:
                counts[event["type"]] = counts.get(event["type"], 0) + 1
            return {
                "events": len(self._events),
                "capacity": self.capacity,
                "last_seq": self._sequence,
                "by_type": counts,
            }
