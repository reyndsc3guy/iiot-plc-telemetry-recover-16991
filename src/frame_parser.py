"""Frame validation entry point for PLC telemetry.

Fault isolation starts here: every malformed frame fails with one
stable diagnostic code so the ingestor can quarantine it without
guessing. Validation order is part of the contract. Missing fields
are reported first, then the register range, then the value range,
then the checksum. Identity fields such as plc_id, seq_no and ts are
checked as part of the missing and value families in the same fixed
sequence the gateway has always used. The parser never returns a
partially valid frame; callers either get a whole Frame or a
FrameError carrying the code."""

from crc_util import compute_crc, crc_matches
from errors import FrameError
from frame_types import Frame
from validation import (
    REGISTER_MAX,
    REGISTER_MIN,
    REQUIRED_FIELDS,
    VALUE_MAX,
    VALUE_MIN,
    check_frame_object,
    check_missing_fields,
    check_plc_id,
    check_register,
    check_seq_no,
    check_ts,
    check_value,
)

__all__ = [
    "Frame",
    "FrameError",
    "REGISTER_MAX",
    "REGISTER_MIN",
    "REQUIRED_FIELDS",
    "VALUE_MAX",
    "VALUE_MIN",
    "compute_crc",
    "parse_frame",
    "try_parse_frame",
]


def parse_frame(raw):
    """Validate one raw frame dict and return a Frame.

    Raises FrameError with code MISSING_FIELD, BAD_REGISTER,
    BAD_VALUE or CRC_MISMATCH. The checksum is verified last so a
    frame with both a range fault and a stale checksum reports the
    range fault, which is the one an operator can act on first."""
    check_frame_object(raw)
    check_missing_fields(raw)
    plc_id = check_plc_id(raw)
    seq_no = check_seq_no(raw)
    ts = check_ts(raw)
    register = check_register(raw)
    value = check_value(raw)
    if not crc_matches(plc_id, seq_no, register, value, raw["crc"]):
        expected = compute_crc(plc_id, seq_no, register, value)
        raise FrameError(
            "CRC_MISMATCH", "crc %r != expected %r" % (raw["crc"], expected))
    return Frame(
        plc_id=plc_id,
        seq_no=seq_no,
        ts=ts,
        register=register,
        value=value,
        crc=int(raw["crc"]),
    )


def try_parse_frame(raw):
    """Return a (frame, error) pair instead of raising.

    Exactly one element of the pair is None. Batch code that prefers
    branching over exception handling can use this form while the
    diagnostic codes stay identical to parse_frame."""
    try:
        return parse_frame(raw), None
    except FrameError as exc:
        return None, exc
