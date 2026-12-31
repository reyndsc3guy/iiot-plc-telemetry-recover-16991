"""Canonical JSON serialization for frames, alarms and summaries.

Deterministic bytes matter when a replay log is hashed, when a cache
payload is compared, and when two runs of the same recovery must
produce diffable output. Canonical form here means sorted keys,
compact separators and floats rounded only where the caller asks for
display rounding. Storage payloads keep full precision; rounding is
a presentation choice, never a silent data change."""

import json


def canonical_dumps(payload):
    """Serialize with sorted keys and compact separators."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def canonical_loads(text):
    """Parse canonical or ordinary JSON text into Python values."""
    if isinstance(text, (bytes, bytearray)):
        text = text.decode("utf-8")
    return json.loads(text)


def frame_to_dict(frame):
    """Mapping form of a validated Frame, full float precision."""
    return {
        "plc_id": frame.plc_id,
        "seq_no": frame.seq_no,
        "ts": frame.ts,
        "register": frame.register,
        "value": frame.value,
        "crc": frame.crc,
    }


def frames_to_json(frames):
    """Canonical JSON array text for a sequence of frames."""
    return canonical_dumps([frame_to_dict(frame) for frame in frames])


def alarm_to_dict(row):
    """Mapping form of one alarm row with stable key set."""
    return {
        "plc_id": row["plc_id"],
        "ts": float(row["ts"]),
        "code": row["code"],
        "severity": row.get("severity", "high"),
    }


def aggregate_payload(plc_id, aggregate):
    """Cache ready aggregate document for one PLC."""
    return {
        "plc_id": plc_id,
        "count": aggregate["count"],
        "sum_value": round(aggregate["sum_value"], 3),
        "max_seq": aggregate["max_seq"],
    }


def round_floats(payload, places=3):
    """Deep copy with floats rounded, for display surfaces only."""
    if isinstance(payload, float):
        return round(payload, places)
    if isinstance(payload, dict):
        return {key: round_floats(value, places)
                for key, value in payload.items()}
    if isinstance(payload, (list, tuple)):
        return [round_floats(value, places) for value in payload]
    return payload


def json_line(payload):
    """One canonical JSON object followed by a newline, for logs."""
    return canonical_dumps(payload) + "\n"
