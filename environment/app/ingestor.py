"""Batch ingestor for PLC telemetry frames.

Known fault modes in this baseline, documented for the recovery task:
frames that arrive out of order are dropped once a larger sequence
number has been seen for the same PLC, and one poison frame aborts the
whole batch. Both break the frame conservation invariant
accepted + dead_lettered + duplicates == input_total.
"""

from dataclasses import dataclass

from frame_parser import parse_frame


@dataclass
class IngestResult:
    accepted: list
    dead_letter: list
    duplicates: int = 0
    late_accepted: int = 0

    @property
    def total_accounted(self):
        return len(self.accepted) + len(self.dead_letter) + self.duplicates


class Ingestor:
    """Arrival-order ingestor with a per-PLC high water mark."""

    def __init__(self, watermark_seconds=5.0):
        if watermark_seconds < 0:
            raise ValueError("watermark_seconds must be >= 0")
        self.watermark_seconds = float(watermark_seconds)
        self._max_seq = {}

    def ingest_batch(self, frames):
        accepted = []
        dead_letter = []
        duplicates = 0
        for raw in frames:
            frame = parse_frame(raw)
            seen_max = self._max_seq.get(frame.plc_id, -1)
            if frame.seq_no < seen_max:
                continue
            self._max_seq[frame.plc_id] = frame.seq_no
            accepted.append(frame)
        return IngestResult(accepted, dead_letter, duplicates, 0)
