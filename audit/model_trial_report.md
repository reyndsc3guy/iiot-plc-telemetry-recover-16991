# Model Trial Report

Scope: builder-executed isolated trial in the local sandbox,
offline, standard library only, no Docker and no separate model
endpoint. The isolated copy contained only the environment tree;
tests, solution, checkpoints and audit were verified absent
before the reference repair was applied from outside and the
harness was run against the seeded fixture.

Harness metrics from the isolated run:

    {"alarm_window_count": 200, "dead_by_code": {"BAD_REGISTER": 89, "BAD_VALUE": 60, "CRC_MISMATCH": 83, "MISSING_FIELD": 69}, "elapsed_s": 0.165044, "expected_dead_lettered": 301, "expected_valid": 7699, "first_pass": {"accepted": 7699, "conservation_ok": true, "dead_lettered": 301, "duplicates": 0, "inserted": 7699, "late_accepted": 7583, "total_stored": 7699}, "frames_sha256": "03eae62833058c43a492ab1ae06f5cc404ffc4c59cb687fb94474b210d7a4646", "input_total": 8000, "parity_ok": true, "replay_pass": {"accepted": 0, "conservation_ok": true, "dead_lettered": 301, "duplicates": 7699, "inserted": 0, "total_stored": 7699}, "seed": 716991}

Steps with measured durations are in model_trial_log.jsonl.
Parity in the isolated copy matches the fixture-side expected
counts, which is the same evidence the verifier checks.
