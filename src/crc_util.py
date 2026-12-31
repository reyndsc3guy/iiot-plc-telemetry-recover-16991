"""Checksum helpers for Modbus style telemetry frames.

The wire checksum is the low sixteen bits of CRC-32 over a canonical
pipe joined payload. Canonicalization matters more than the hash
itself: the value is rendered with exactly three decimals so a PLC
firmware build and this gateway agree byte for byte even when one
side holds 10.5 and the other holds 10.5000000001 after a float
round trip through JSON. Keeping the payload builder in one small
module means the parser, the synthetic stream generator and the
tests all checksum the identical string."""

import zlib

CRC_MASK = 0xFFFF
VALUE_DECIMALS = 3


def canonical_payload(plc_id, seq_no, register, value):
    """Render the exact string the checksum is computed over."""
    return "%s|%s|%s|%.*f" % (
        plc_id, seq_no, register, VALUE_DECIMALS, float(value))


def compute_crc(plc_id, seq_no, register, value):
    """Low sixteen bits of CRC-32 over the canonical payload."""
    payload = canonical_payload(plc_id, seq_no, register, value)
    return zlib.crc32(payload.encode("utf-8")) & CRC_MASK


def crc_matches(plc_id, seq_no, register, value, crc):
    """True when the supplied checksum equals the recomputed one."""
    if not isinstance(crc, int) or isinstance(crc, bool):
        return False
    return crc == compute_crc(plc_id, seq_no, register, value)


def frame_crc(frame):
    """Checksum of a validated Frame or a raw frame mapping."""
    if isinstance(frame, dict):
        return compute_crc(frame["plc_id"], frame["seq_no"],
                           frame["register"], frame["value"])
    return compute_crc(frame.plc_id, frame.seq_no,
                       frame.register, frame.value)


def describe_crc(plc_id, seq_no, register, value):
    """Diagnostic bundle used when a mismatch needs explaining."""
    payload = canonical_payload(plc_id, seq_no, register, value)
    return {
        "payload": payload,
        "crc": compute_crc(plc_id, seq_no, register, value),
        "mask": CRC_MASK,
    }
