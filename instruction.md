# PLC Telemetry Recovery: Fault Diagnosis Task

## Fault modes first

An edge gateway ingests Modbus-style telemetry frames from 32 PLCs into
a FastAPI and Postgres 16 pipeline. Four coupled faults corrupt the
data path, and each one breaks a boundary invariant that the others
depend on:

1. Out-of-order frames are dropped. The ingestor tracks a per-PLC high
   water mark and silently discards any frame whose sequence number is
   below it, so normal network jitter loses valid readings.
2. Poison frames stall the batch. One frame with a bad CRC, an
   out-of-range register or a missing field raises out of the batch
   loop, so every healthy frame behind it is lost with it.
3. Checkpoint replay duplicates. The store appends without a unique
   key, so crash recovery replaying a buffered window doubles stored
   frames and every aggregate counter.
4. Alarm history locks and lies. History queries scan all alarms with
   exclusive time bounds, returning duplicates in arrival order and
   dropping alarms that sit exactly on the window edge.

Repair the modules under environment/app so every invariant below
holds at once. The seeded fixture (seed 716991, 32 PLCs, 8000 frames)
injects all four faults together; a fix that handles only one fault
still fails parity.

## Frame contract

A raw frame is a dict with fields plc_id, seq_no, ts, register, value
and crc.

- plc_id: non-empty string, for example PLC-00.
- seq_no: integer, minimum 0.
- ts: finite number, epoch seconds.
- register: integer in the inclusive range 0 to 9999.
- value: finite number in the inclusive range -1000.0 to 1000.0.
- crc: low 16 bits of CRC-32 over the UTF-8 string formed as
  plc_id, seq_no, register and value with three decimals, joined by
  the pipe character. frame_parser.compute_crc implements this.

Validation order is fixed: missing fields first, then register range,
then value range, then CRC. Diagnostic codes are MISSING_FIELD,
BAD_REGISTER, BAD_VALUE and CRC_MISMATCH. parse_frame raises FrameError
carrying the code and never returns a partially valid frame.

## Ingestor contract

Ingestor(watermark_seconds=5.0).ingest_batch(frames) returns an
IngestResult with accepted, dead_letter, duplicates and late_accepted.

- Conservation: len(accepted) + len(dead_letter) + duplicates equals
  the input length for every batch, including empty and all-poison
  batches. No frame may vanish uncounted.
- Ordering: accepted frames are sorted by (plc_id, seq_no). Valid
  frames are never dropped for arriving out of order.
- Watermark: a frame whose ts is strictly below the maximum ts seen so
  far minus watermark_seconds counts as late_accepted. A frame exactly
  on the watermark edge is not late. Late frames are still accepted;
  lateness is reported, never punished with data loss.
- Poison isolation: a frame that fails validation is appended to
  dead_letter as a dict with frame, code and detail keys, and the
  batch continues with the next frame.
- Duplicates: a valid frame whose (plc_id, seq_no) key was already
  accepted, in this batch or an earlier one, counts as one duplicate
  and is not accepted again. A repeated poison frame is dead lettered
  again, not counted as a duplicate, because it never entered the
  accepted key space.

## Checkpoint contract

CheckpointRepo stores accepted frames under the unique key
(plc_id, seq_no), mirroring the primary key in environment/db/schema.sql.

- upsert_frames(frames) returns (inserted, duplicates). Aggregates move
  only for genuinely new keys.
- replay(frames) is the same idempotent upsert: replaying any window
  inserts 0 and leaves total_count and every aggregate unchanged.
- aggregate(plc_id) returns count, sum_value and max_seq; an unknown
  PLC returns count 0, sum_value 0.0 and max_seq -1.
- commit_checkpoint(name) snapshots frames and aggregates atomically.
  rollback(name) restores both together; rolling back an unknown name
  raises KeyError. After rollback, replaying frames that were stored
  before the checkpoint still inserts 0.

## Alarm contract

AlarmEngine keeps history indexed per PLC, mirroring the (plc_id, ts)
index in the schema. A global scan per query is the fault being
repaired, not an acceptable design.

- add_alarm(plc_id, ts, code, severity) returns True when stored and
  False when an identical (plc_id, ts, code) alarm already exists.
- query(plc_id, start, end) returns alarms for that PLC only, with
  both bounds inclusive, deduplicated, sorted by (ts, code). Each row
  is a dict with plc_id, ts, code and severity.
- raise_if_breach(plc_id, ts, value, threshold) raises when value is
  greater than or equal to threshold. Equality is a breach.

## Recovery contract

recovery_cli.replay_log(frames, ingestor=None, repo=None) replays a
buffered log and returns input_total, accepted, dead_lettered,
duplicates, inserted, late_accepted, total_stored, aggregates,
elapsed_s and conservation_ok. Replaying the full seeded log must
finish in under 20 seconds, match the fixture-side expected counts
and per-PLC aggregates exactly, and a second and third replay must
insert 0 with unchanged aggregates.

## Boundaries of the task

- Edit only environment/app. Tests, fixtures and audit material are
  grading surface and must not be modified or read by application code.
- Core modules must run on the Python standard library alone. FastAPI
  is a lazy HTTP shell in main.py; no network calls in the core.
- Deterministic behavior only: same input, same output, every run.
- The database schema already carries the unique key and the
  (plc_id, ts) index; the in-process store and alarm index must honor
  the same semantics so offline and containerized runs agree.
