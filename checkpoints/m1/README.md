# Checkpoint M1: Faulty Baseline Reproduced

State: the environment ships with all four faults live. Out-of-order
frames are dropped by the high water mark, a poison frame aborts the
batch, checkpoint replay appends duplicates and alarm queries scan
with exclusive bounds. The seeded fixture (seed 716991, 8000 frames)
injects every fault at deterministic positions.

Verify: run the behavior suite against the unmodified tree and confirm
it fails, then run the harness and confirm it aborts on a poison frame.

    python3 -m unittest discover -s tests -v
    python3 environment/tools/harness.py
