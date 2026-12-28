"""Deterministic synthetic PLC telemetry fixture, seed 716991.

Generates 32 PLCs with 250 frames each, 8000 frames total. Faults are
injected at fixed positions so expected counts can be computed without
touching the application code: CRC corruption, out-of-range registers,
missing fields and out-of-range values, each frame carrying at most one
fault. Arrival order is jittered inside fixed chunks to emulate network
reordering on the gateway uplink. All data is synthetic.
"""

import hashlib
import json
import random
import zlib

SEED = 716991
PLC_COUNT = 32
FRAME_COUNT = 8000
BASE_TS = 1700000000.0


def _crc(plc_id, seq_no, register, value):
    payload = "%s|%s|%s|%.3f" % (plc_id, seq_no, register, float(value))
    return zlib.crc32(payload.encode("utf-8")) & 0xFFFF


def _build(seed, plc_count, frame_count):
    """Return pre-jitter rows of (frame, fault_code_or_None)."""
    rng = random.Random(seed)
    per_plc = frame_count // plc_count
    rows = []
    for plc_index in range(plc_count):
        plc_id = "PLC-%02d" % plc_index
        for seq_no in range(per_plc):
            value = round(rng.uniform(0.0, 100.0), 3)
            register = 100 + (seq_no % 50)
            ts = round(BASE_TS + seq_no * 2.0 + plc_index * 0.01, 3)
            frame = {
                "plc_id": plc_id,
                "seq_no": seq_no,
                "ts": ts,
                "register": register,
                "value": value,
                "crc": _crc(plc_id, seq_no, register, value),
            }
            index = plc_index * per_plc + seq_no
            fault = None
            if index % 97 == 13:
                frame["crc"] = frame["crc"] ^ 0x5A5A
                fault = "CRC_MISMATCH"
            elif index % 89 == 7:
                frame["register"] = 99999
                frame["crc"] = _crc(plc_id, seq_no, 99999, value)
                fault = "BAD_REGISTER"
            elif index % 113 == 5:
                del frame["value"]
                fault = "MISSING_FIELD"
            elif index % 131 == 3:
                frame["value"] = 99999.0
                frame["crc"] = _crc(plc_id, seq_no, register, 99999.0)
                fault = "BAD_VALUE"
            rows.append((frame, fault))
    return rows


def generate_frames(seed=SEED, plc_count=PLC_COUNT, frame_count=FRAME_COUNT):
    """Return the jittered arrival-order frame list."""
    rows = _build(seed, plc_count, frame_count)
    frames = [frame for frame, _fault in rows]
    shuffler = random.Random(seed + 1)
    jittered = []
    for start in range(0, len(frames), 64):
        chunk = frames[start:start + 64]
        shuffler.shuffle(chunk)
        jittered.extend(chunk)
    return jittered


def expected_summary(seed=SEED, plc_count=PLC_COUNT, frame_count=FRAME_COUNT):
    """Expected counts and aggregates computed from fixture rules only."""
    rows = _build(seed, plc_count, frame_count)
    dead_by_code = {}
    aggregates = {}
    valid = 0
    for frame, fault in rows:
        if fault is not None:
            dead_by_code[fault] = dead_by_code.get(fault, 0) + 1
            continue
        valid += 1
        agg = aggregates.setdefault(
            frame["plc_id"], {"count": 0, "sum_value": 0.0, "max_seq": -1}
        )
        agg["count"] += 1
        agg["sum_value"] += frame["value"]
        if frame["seq_no"] > agg["max_seq"]:
            agg["max_seq"] = frame["seq_no"]
    for agg in aggregates.values():
        agg["sum_value"] = round(agg["sum_value"], 3)
    canonical = json.dumps(
        [frame for frame, _fault in rows], sort_keys=True, separators=(",", ":")
    )
    return {
        "seed": seed,
        "total": len(rows),
        "valid": valid,
        "dead_lettered": len(rows) - valid,
        "dead_by_code": dead_by_code,
        "aggregates": aggregates,
        "frames_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
    }


if __name__ == "__main__":
    print(json.dumps(expected_summary(), sort_keys=True))
