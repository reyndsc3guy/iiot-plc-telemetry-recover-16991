"""Event time watermark tracking for late frame accounting.

Network jitter reorders frames, so arrival order and event time
disagree. The watermark is the highest event timestamp observed so
far minus a grace window. Frames older than that line are reported
as late so operators can see uplink trouble, while still being
accepted: lateness is telemetry about the network, never a reason
to discard a valid reading. The tracker is deliberately small and
stateful across batches, matching how a gateway process experiences
the stream."""


class WatermarkTracker:
    """Tracks the maximum event time and classifies late arrivals."""

    def __init__(self, watermark_seconds=5.0):
        if watermark_seconds < 0:
            raise ValueError("watermark_seconds must be >= 0")
        self.watermark_seconds = float(watermark_seconds)
        self._max_ts = None
        self._observed = 0
        self._late = 0

    @property
    def max_ts(self):
        """Highest event timestamp observed, or None before any frame."""
        return self._max_ts

    @property
    def watermark(self):
        """Current watermark line, or None before any frame."""
        if self._max_ts is None:
            return None
        return self._max_ts - self.watermark_seconds

    def is_late(self, ts):
        """Classify one timestamp against the current watermark."""
        if self._max_ts is None:
            return False
        return float(ts) <= self._max_ts - self.watermark_seconds

    def observe(self, ts):
        """Classify then fold one accepted timestamp into the maximum.

        Classification happens against the maximum seen before this
        frame, so a frame that itself sets a new maximum is never
        late, and the returned flag can be counted directly."""
        late = self.is_late(ts)
        value = float(ts)
        if self._max_ts is None or value > self._max_ts:
            self._max_ts = value
        self._observed += 1
        if late:
            self._late += 1
        return late

    def snapshot(self):
        """Counters for metrics export and health reporting."""
        return {
            "watermark_seconds": self.watermark_seconds,
            "max_ts": self._max_ts,
            "watermark": self.watermark,
            "observed": self._observed,
            "late": self._late,
        }

    def reset(self):
        """Forget all observations, as after a gateway restart."""
        self._max_ts = None
        self._observed = 0
        self._late = 0
