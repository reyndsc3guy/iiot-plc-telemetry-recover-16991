# Checkpoint M4: Alarm Index, Recovery Parity, Audit

State: alarm history is indexed per PLC with inclusive bisect range
queries and insert-time dedupe, threshold equality raises, and the
recovery replay of the full 8000 frame seeded log reaches exact
parity in well under 20 seconds. Negative controls, mutation testing,
milestone replay, the isolated trial and the compliance scan all run
from audit/verify_all.sh.

Verify: run the alarm and seeded recovery classes, then the full
audit script and confirm it exits zero twice in a row.

    python3 -m unittest discover -s tests -p test_outputs.py -k TestAlarm
    python3 -m unittest discover -s tests -p test_outputs.py -k TestRecoverySeed
    bash audit/verify_all.sh
