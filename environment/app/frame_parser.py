"""Frame validation for PLC telemetry.

Fault isolation starts here: every malformed frame must fail with one
stable diagnostic code so the ingestor can quarantine it without guessing.
Validation order is part of the contract: missing fields first, then
register range, then value range, then CRC. A frame that violates two
rules always reports the earlier code, which keeps dead letter counts
deterministic across replays.
"""

import math
import zlib
from dataclasses import dataclass

REGISTER_MIN = 0
REGISTER_MAX = 9999
VALUE_MIN = -1000.0
VALUE_MAX = 1000.0
REQUIRED_FIELDS = ("plc_id", "seq_no", "ts", "register", "value", "crc")


class FrameError(Exception):
    """A malformed frame carrying a stable diagnostic code."""

    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class Frame:
    plc_id: str
    seq_no: int
    ts: float
    register: int
    value: float
    crc: int


def compute_crc(plc_id, seq_no, register, value):
    """CRC-32 low 16 bits over the canonical frame payload string."""
    payload = "%s|%s|%s|%.3f" % (plc_id, seq_no, register, float(value))
    return zlib.crc32(payload.encode("utf-8")) & 0xFFFF


def _is_number(raw):
    return isinstance(raw, (int, float)) and not isinstance(raw, bool)


def parse_frame(raw):
    """Validate one raw frame dict and return a Frame.

    Raises FrameError with code MISSING_FIELD, BAD_REGISTER, BAD_VALUE
    or CRC_MISMATCH. Never returns a partially valid frame.
    """
    if not isinstance(raw, dict):
        raise FrameError("MISSING_FIELD", "frame is not an object")
    for field in REQUIRED_FIELDS:
        if field not in raw or raw[field] is None:
            raise FrameError("MISSING_FIELD", "missing field: %s" % field)
    plc_id = raw["plc_id"]
    if not isinstance(plc_id, str) or not plc_id:
        raise FrameError("MISSING_FIELD", "plc_id must be a non-empty string")
    seq_no = raw["seq_no"]
    if not isinstance(seq_no, int) or isinstance(seq_no, bool) or seq_no < 0:
        raise FrameError("BAD_VALUE", "seq_no must be an integer >= 0")
    ts = raw["ts"]
    if not _is_number(ts) or not math.isfinite(float(ts)):
        raise FrameError("BAD_VALUE", "ts must be a finite number")
    register = raw["register"]
    if (
        not isinstance(register, int)
        or isinstance(register, bool)
        or register < REGISTER_MIN
        or register > REGISTER_MAX
    ):
        raise FrameError(
            "BAD_REGISTER",
            "register %r outside [%d, %d]" % (register, REGISTER_MIN, REGISTER_MAX),
        )
    value = raw["value"]
    if not _is_number(value) or not math.isfinite(float(value)):
        raise FrameError("BAD_VALUE", "value must be a finite number")
    if float(value) < VALUE_MIN or float(value) > VALUE_MAX:
        raise FrameError(
            "BAD_VALUE", "value %r outside [%s, %s]" % (value, VALUE_MIN, VALUE_MAX)
        )
    expected = compute_crc(plc_id, seq_no, register, value)
    if raw["crc"] != expected:
        raise FrameError(
            "CRC_MISMATCH", "crc %r != expected %r" % (raw["crc"], expected)
        )
    return Frame(
        plc_id=plc_id,
        seq_no=seq_no,
        ts=float(ts),
        register=register,
        value=float(value),
        crc=int(raw["crc"]),
    )
