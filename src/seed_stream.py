"""Small deterministic synthetic stream for rehearsals and demos.

The command line rehearsal needs realistic frames without depending
on any external fixture: a handful of PLCs emitting in-order readings
with correct checksums, generated from a fixed seed so two runs are
byte identical. This stream is intentionally healthy. Fault
injection belongs to the grading fixture, while the rehearsal stream
exists to prove the wiring end to end on data nobody has to trust."""

import random

from crc_util import compute_crc

BASE_TS = 1700000000.0


def synthetic_frames(plc_count=4, frames_per_plc=25, seed=16991,
                     base_ts=BASE_TS):
    """Healthy raw frames for plc_count PLCs, arrival order shuffled.

    Shuffling inside fixed chunks emulates uplink jitter while the
    fixed seed keeps the exact arrival order reproducible."""
    if plc_count <= 0 or frames_per_plc <= 0:
        raise ValueError("plc_count and frames_per_plc must be > 0")
    rng = random.Random(seed)
    frames = []
    for plc_index in range(plc_count):
        plc_id = "PLC-%02d" % plc_index
        for seq_no in range(frames_per_plc):
            register = 100 + (seq_no % 50)
            value = round(rng.uniform(0.0, 100.0), 3)
            frames.append({
                "plc_id": plc_id,
                "seq_no": seq_no,
                "ts": round(base_ts + seq_no * 2.0 + plc_index * 0.01, 3),
                "register": register,
                "value": value,
                "crc": compute_crc(plc_id, seq_no, register, value),
            })
    shuffler = random.Random(seed + 7)
    jittered = []
    for start in range(0, len(frames), 16):
        chunk = frames[start:start + 16]
        shuffler.shuffle(chunk)
        jittered.extend(chunk)
    return jittered


def stream_summary(frames):
    """PLC roster and frame count for a generated stream."""
    plc_ids = sorted({frame["plc_id"] for frame in frames})
    return {"frames": len(frames), "plc_ids": plc_ids, "plcs": len(plc_ids)}
