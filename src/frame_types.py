"""Value types shared by every stage of the telemetry pipeline.

A validated Frame is immutable: once the parser has vouched for a
reading, no later stage may quietly rewrite its sequence number or
value, because aggregates, checkpoints and replay all key off those
fields. IngestResult carries the conservation accounting for one
batch so callers can prove that accepted plus dead lettered plus
duplicates equals the input length instead of trusting it."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Frame:
    """One validated PLC telemetry reading."""

    plc_id: str
    seq_no: int
    ts: float
    register: int
    value: float
    crc: int

    @property
    def key(self):
        """The idempotency key mirrored by the database primary key."""
        return (self.plc_id, self.seq_no)

    def sort_key(self):
        """Canonical ordering key: PLC first, then sequence number."""
        return (self.plc_id, self.seq_no)

    def to_dict(self):
        """Plain mapping form for JSON, storage and cache payloads."""
        return {
            "plc_id": self.plc_id,
            "seq_no": self.seq_no,
            "ts": self.ts,
            "register": self.register,
            "value": self.value,
            "crc": self.crc,
        }

    def with_value(self, value):
        """Copy with a different value; the original stays untouched."""
        return Frame(self.plc_id, self.seq_no, self.ts,
                     self.register, float(value), self.crc)


@dataclass
class IngestResult:
    """Accounting for one ingested batch.

    accepted holds validated Frame objects, dead_letter holds one
    mapping per poison frame with frame, code and detail keys, and
    the two counters track duplicates and late arrivals. The batch
    is conserved when the three populations sum to the input size."""

    accepted: list = field(default_factory=list)
    dead_letter: list = field(default_factory=list)
    duplicates: int = 0
    late_accepted: int = 0

    @property
    def total_accounted(self):
        """Frames explained by this result across all three outcomes."""
        return len(self.accepted) + len(self.dead_letter) + self.duplicates

    def conservation_ok(self, input_total):
        """True when every input frame is accounted for exactly once."""
        return self.total_accounted == input_total

    def dead_letter_by_code(self):
        """Histogram of quarantine codes for operator dashboards."""
        counts = {}
        for entry in self.dead_letter:
            code = entry.get("code", "UNKNOWN")
            counts[code] = counts.get(code, 0) + 1
        return counts

    def accepted_keys(self):
        """Idempotency keys of the accepted frames in stored order."""
        return [frame.key for frame in self.accepted]

    def summary(self):
        """Compact counters safe to embed in logs and HTTP replies."""
        return {
            "accepted": len(self.accepted),
            "dead_lettered": len(self.dead_letter),
            "duplicates": self.duplicates,
            "late_accepted": self.late_accepted,
            "total_accounted": self.total_accounted,
            "dead_letter_by_code": self.dead_letter_by_code(),
        }
