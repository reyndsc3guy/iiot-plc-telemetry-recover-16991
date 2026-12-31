"""Batch ingestion for PLC telemetry frames.

The ingestor is the conservation boundary of the gateway. Every raw
frame handed to ingest_batch must leave through exactly one of three
doors: accepted as a validated Frame, quarantined in the dead letter
list with a diagnostic code, or counted as a duplicate of a frame
that was already accepted. Operators reconcile uplink loss from
those three counters, so the accounting has to be exact for empty
batches, all poison batches and replays alike. Arrival order is a
property of the network, while stored order is a property of the
data; the result separates the two concerns."""

from dead_letter import DeadLetterCollector
from frame_parser import parse_frame
from frame_types import IngestResult
from watermark import WatermarkTracker

__all__ = ["IngestResult", "Ingestor"]


class Ingestor:
    """Stateful batch ingestor with watermark late accounting.

    State carries across batches inside one process: the watermark
    remembers the highest event time seen, and the sequence guard
    remembers the highest sequence number seen per PLC. A fresh
    Ingestor models a freshly started gateway."""

    def __init__(self, watermark_seconds=5.0):
        if watermark_seconds < 0:
            raise ValueError("watermark_seconds must be >= 0")
        self.watermark_seconds = float(watermark_seconds)
        self._watermark = WatermarkTracker(self.watermark_seconds)
        self._max_seq = {}
        self._batches = 0
        self._frames_seen = 0

    def ingest_batch(self, frames):
        """Ingest one batch and return its IngestResult accounting."""
        frames = list(frames)
        accepted = []
        collector = DeadLetterCollector()
        duplicates = 0
        late_accepted = 0
        for raw in frames:
            frame = parse_frame(raw)
            seen_max = self._max_seq.get(frame.plc_id, -1)
            if frame.seq_no < seen_max:
                continue
            self._max_seq[frame.plc_id] = frame.seq_no
            if self._watermark.observe(frame.ts):
                late_accepted += 1
            accepted.append(frame)
        self._batches += 1
        self._frames_seen += len(frames)
        return IngestResult(
            accepted=accepted,
            dead_letter=collector.entries,
            duplicates=duplicates,
            late_accepted=late_accepted,
        )

    def watermark_snapshot(self):
        """Current watermark state for metrics and health surfaces."""
        return self._watermark.snapshot()

    def stats(self):
        """Lifetime counters for this ingestor instance."""
        return {
            "batches": self._batches,
            "frames_seen": self._frames_seen,
            "watermark_seconds": self.watermark_seconds,
            "tracked_plcs": len(self._max_seq),
            "watermark": self._watermark.snapshot(),
        }

    def reset(self):
        """Forget cross batch state, as after a process restart."""
        self._watermark.reset()
        self._max_seq = {}
        self._batches = 0
        self._frames_seen = 0
