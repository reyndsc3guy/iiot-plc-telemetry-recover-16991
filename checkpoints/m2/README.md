# Checkpoint M2: Reorder and Poison Isolation

State: the ingestor holds arrivals in a watermark reorder buffer keyed
by (plc_id, seq_no), counts late frames without dropping them, dedupes
by key and quarantines poison frames to dead letter with exact
diagnostic codes. Conservation holds on every batch shape.

Verify: apply the reference repair in a scratch copy and run the
reorder and poison test classes.

    bash solution/solve.sh
    python3 -m unittest discover -s tests -p test_outputs.py -k TestReorder
    python3 -m unittest discover -s tests -p test_outputs.py -k TestPoison
