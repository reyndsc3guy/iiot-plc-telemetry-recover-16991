# Checkpoint M3: Idempotent Checkpoint and Rollback

State: the store upserts by the unique (plc_id, seq_no) key and moves
aggregates only for new keys, so crash replay inserts zero duplicates.
Checkpoint commit snapshots frames and aggregates together and
rollback restores both atomically.

Verify: with the repair applied, run the checkpoint test class,
including double replay and rollback restoration.

    python3 -m unittest discover -s tests -p test_outputs.py -k TestCheckpoint
