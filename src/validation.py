"""Field level validation rules for raw telemetry frames.

Each checker owns exactly one boundary invariant and raises FrameError
with the diagnostic code the contract assigns to that boundary. The
parser composes the checkers in the fixed contract order, so a frame
violating two rules always reports the earlier code and dead letter
histograms stay deterministic across replays. Boolean values are
rejected wherever a number is required, because JSON true arriving
in a register field is a wiring fault, not the number one."""

import math

from errors import FrameError

REGISTER_MIN = 0
REGISTER_MAX = 9999
VALUE_MIN = -1000.0
VALUE_MAX = 1000.0
REQUIRED_FIELDS = ("plc_id", "seq_no", "ts", "register", "value", "crc")


def is_number(raw):
    """True for real int or float values, never for booleans."""
    return isinstance(raw, (int, float)) and not isinstance(raw, bool)


def is_integer(raw):
    """True for genuine integers, never for booleans or floats."""
    return isinstance(raw, int) and not isinstance(raw, bool)


def check_frame_object(raw):
    """The payload must be a mapping before any field can be read."""
    if not isinstance(raw, dict):
        raise FrameError("MISSING_FIELD", "frame is not an object")
    return raw


def check_missing_fields(raw):
    """Every required field must be present and not null."""
    for name in REQUIRED_FIELDS:
        if name not in raw or raw[name] is None:
            raise FrameError("MISSING_FIELD", "missing field: %s" % name)
    return raw


def check_plc_id(raw):
    """PLC identifiers are non-empty strings such as PLC-00."""
    plc_id = raw["plc_id"]
    if not isinstance(plc_id, str) or not plc_id:
        raise FrameError("MISSING_FIELD", "plc_id must be a non-empty string")
    return plc_id


def check_seq_no(raw):
    """Sequence numbers are integers starting at zero per PLC."""
    seq_no = raw["seq_no"]
    if not is_integer(seq_no) or seq_no < 0:
        raise FrameError("BAD_VALUE", "seq_no must be an integer >= 0")
    return seq_no


def check_ts(raw):
    """Timestamps are finite epoch seconds; NaN would poison sorting."""
    ts = raw["ts"]
    if not is_number(ts) or not math.isfinite(float(ts)):
        raise FrameError("BAD_VALUE", "ts must be a finite number")
    return float(ts)


def check_register(raw):
    """Register addresses live in the inclusive range 0 to 9999."""
    register = raw["register"]
    if not is_integer(register) or register < REGISTER_MIN or register > REGISTER_MAX:
        raise FrameError(
            "BAD_REGISTER",
            "register %r outside [%d, %d]" % (register, REGISTER_MIN, REGISTER_MAX))
    return register


def check_value(raw):
    """Reading values are finite and inside the inclusive sensor range."""
    value = raw["value"]
    if not is_number(value) or not math.isfinite(float(value)):
        raise FrameError("BAD_VALUE", "value must be a finite number")
    if float(value) < VALUE_MIN or float(value) > VALUE_MAX:
        raise FrameError(
            "BAD_VALUE", "value %r outside [%s, %s]" % (value, VALUE_MIN, VALUE_MAX))
    return float(value)


def bounds_summary():
    """The numeric contract in one mapping for docs and diagnostics."""
    return {
        "register_min": REGISTER_MIN,
        "register_max": REGISTER_MAX,
        "value_min": VALUE_MIN,
        "value_max": VALUE_MAX,
        "required_fields": list(REQUIRED_FIELDS),
    }
