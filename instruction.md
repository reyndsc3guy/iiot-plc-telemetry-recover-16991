# PLC Telemetry Recovery, version 3.0.0

## Fault modes first

An edge gateway ingests Modbus style telemetry frames from 32 PLCs
into a Python pipeline backed by Postgres 16 and Redis. Four coupled
faults corrupt the data path, and each one breaks a boundary
invariant that the others depend on:

1. Out-of-order frames are dropped instead of reordered, so normal
   network jitter loses valid readings.
2. Poison frames stall the batch. One frame with a bad CRC, an
   out-of-range register or a missing field aborts the batch loop,
   so every healthy frame behind it is lost with it.
3. Checkpoint replay duplicates. The store appends without honoring
   the unique key, so crash recovery replaying a buffered window
   doubles stored frames and every aggregate counter, and rollback
   does not restore aggregates together with frames.
4. Alarm history excludes its edges. History queries use exclusive
   time bounds, return duplicates in arrival order, and treat a
   reading exactly at threshold as safe.

Repair the modules under src so every invariant below holds at once.
The seeded fixture with seed 716991, 32 PLCs and 8000 frames injects
all four faults together; a fix that handles only one fault still
fails parity. Edit only src. Tests, fixtures, audit material and
solution material are grading surface and must not be modified or
read by application code.

## Runtime architecture

The application is a flat module tree under src with entry point
python3 -B -m cli and PYTHONPATH pointing at src. The pipeline
module wires ingestion, checkpoint storage, alarm handling, metrics,
audit logging, sharding, retry and serialization together. The HTTP
service is a real ThreadingHTTPServer listening on a TCP port, and
every endpoint delegates to the pipeline, so HTTP behavior and
library behavior cannot drift apart.

Real infrastructure is part of the contract:

1. When PGHOST is set, the database store connects to Postgres with
   the pg8000 driver through pg8000.dbapi and executes real SQL:
   frame upserts guarded by the primary key, dead letter inserts,
   alarm inserts, checkpoint markers and aggregate refresh. The
   schema lives in db/init/001_schema.sql and runs on PostgreSQL
   16.4. Connections and cursors close in finally blocks.
2. When REDIS_HOST is set, the cache store connects to Redis with
   the redis client through redis.Redis and executes real commands:
   ping, setex for aggregate documents with a TTL, get, delete and
   sadd for PLC and frame membership sets. Clients close in finally
   blocks. Without REDIS_HOST an in-process cache with the same
   expiry semantics carries offline runs.
3. GET /health probes Postgres with SELECT 1 and Redis with PING
   when those endpoints are configured, and reports db and cache
   booleans plus stored and alarm counts.

Docker Compose defines five services on an internal bridge network.
The db service runs postgres:16.4-alpine with a pg_isready
healthcheck and mounts db/init into the init directory. The cache
service runs redis:7.2-alpine with a redis-cli ping healthcheck.
The api service builds the application image, bind mounts src read
only, waits for healthy db and cache, and serves HTTP on port 8080
with its own /health healthcheck. The solve service mounts only src
read write for repair work. The verify service waits for healthy
db, cache and api, receives PGHOST, REDIS_HOST, API_BASE_URL and
REQUIRE_LIVE_INFRA=1, mounts tests at a separate read only path, and
runs the unittest suite directly against the mounted code.

Direct dependencies are pinned in requirements.lock: pg8000 1.31.2
under BSD-3-Clause and redis 5.2.1 under MIT, plus their transitive
dependencies. The Dockerfile installs that lock file and packages
only requirements.lock, src, db/init, fixtures and instruction.md.

## Frame contract

A raw frame is a dict with fields plc_id, seq_no, ts, register,
value and crc.

1. plc_id is a non-empty string, for example PLC-00.
2. seq_no is an integer with minimum 0.
3. ts is a finite number in epoch seconds.
4. register is an integer in the inclusive range 0 to 9999.
5. value is a finite number in the inclusive range -1000.0 to
   1000.0.
6. crc is the low 16 bits of CRC-32 over the UTF-8 string formed as
   plc_id, seq_no, register and value with three decimals, joined
   by the pipe character. frame_parser.compute_crc implements this.

Validation order is fixed: missing fields first, then register
range, then value range, then CRC. Diagnostic codes are
MISSING_FIELD, BAD_REGISTER, BAD_VALUE and CRC_MISMATCH. parse_frame
raises FrameError carrying the code and never returns a partially
valid frame. Booleans are not numbers for register, value, seq_no
or ts. Non-finite values and timestamps are BAD_VALUE.

## Ingestor contract

Ingestor(watermark_seconds=5.0).ingest_batch(frames) returns an
IngestResult with accepted, dead_letter, duplicates and
late_accepted. IngestResult also exposes total_accounted and
conservation_ok(input_total).

1. Conservation: len(accepted) + len(dead_letter) + duplicates
   equals the input length for every batch, including empty and
   all-poison batches. No frame may vanish uncounted.
2. Ordering: accepted frames are sorted by (plc_id, seq_no). Valid
   frames are never dropped for arriving out of order.
3. Watermark: a frame whose ts is strictly below the maximum ts
   seen so far minus watermark_seconds counts as late_accepted. A
   frame exactly on the watermark edge is not late. Late frames are
   still accepted; lateness is reported, never punished with data
   loss. Watermark state carries across batches in one process.
4. Poison isolation: a frame that fails validation is appended to
   dead_letter as a dict with frame, code and detail keys, and the
   batch continues with the next frame.
5. Duplicates: a valid frame whose (plc_id, seq_no) key was already
   accepted, in this batch or an earlier one, counts as one
   duplicate and is not accepted again. The first accepted copy
   wins. A repeated poison frame is dead lettered again, not
   counted as a duplicate, because it never entered the accepted
   key space. A valid frame arriving after a poison frame with the
   same key is accepted.

## Checkpoint contract

CheckpointRepo stores accepted frames under the unique key
(plc_id, seq_no), mirroring the primary key in
db/init/001_schema.sql.

1. upsert_frames(frames) returns (inserted, duplicates). Aggregates
   move only for genuinely new keys.
2. replay(frames) is the same idempotent upsert: replaying any
   window inserts 0 and leaves total_count and every aggregate
   unchanged.
3. aggregate(plc_id) returns count, sum_value and max_seq; an
   unknown PLC returns count 0, sum_value 0.0 and max_seq -1.
   aggregates() returns every PLC aggregate in sorted PLC order.
4. commit_checkpoint(name) snapshots frames and aggregates
   atomically. rollback(name) restores both together; rolling back
   an unknown name raises KeyError. After rollback, replaying
   frames that were stored before the checkpoint still inserts 0,
   while frames first stored after the checkpoint can be inserted
   again. Multiple named checkpoints stay independent.

## Alarm contract

AlarmEngine keeps history bucketed per PLC, mirroring the
(plc_id, ts) index in the schema.

1. add_alarm(plc_id, ts, code, severity="high") returns True when
   stored and False when an identical (plc_id, ts, code) alarm
   already exists.
2. query(plc_id, start, end) returns alarms for that PLC only, with
   both bounds inclusive, deduplicated, sorted by (ts, code). Each
   row is a dict with plc_id, ts, code and severity.
3. raise_if_breach(plc_id, ts, value, threshold) raises when value
   is greater than or equal to threshold. Equality is a breach. It
   returns True when an alarm was stored and False otherwise,
   including when the same alarm identity already exists.

## Recovery contract

recovery_cli.replay_log(frames, ingestor=None, repo=None) replays a
buffered log and returns input_total, accepted, dead_lettered,
duplicates, inserted, late_accepted, total_stored, aggregates,
elapsed_s and conservation_ok. Replaying the full seeded log must
finish in under 20 seconds, match the fixture side expected counts
and per PLC aggregates exactly, and a second and third replay must
insert 0 with unchanged aggregates. The duplicates field combines
ingestor level and store level duplicates.

## HTTP contract

The api service exposes these endpoints, all delegating to the
pipeline:

1. GET /health returns status, db, cache, db_enabled,
   cache_enabled, stored, alarms and probe_ms. Status is ok with
   HTTP 200 when every configured dependency answers, and degraded
   with HTTP 503 otherwise.
2. POST /ingest with a frames list returns input_total, accepted,
   dead_lettered, dead_letter_by_code, duplicates, inserted,
   db_inserted, dead_letter_rows, late_accepted, total_stored,
   conservation_ok, aggregates, cache_keys, shards_touched and
   watermark. Accepted frames are mirrored to Postgres and cached
   aggregates are written to Redis when those services are
   configured.
3. POST /replay with a frames list returns the recovery contract
   metrics.
4. POST /alarms with plc_id, ts, code and optional severity returns
   stored, db_stored, alarm and total_alarms.
5. POST /alarms/breach with plc_id, ts, value, threshold and
   optional code returns raised, db_stored, threshold and
   total_alarms.
6. GET /alarms with plc_id, start and end query parameters returns
   the inclusive sorted alarm window and its count.
7. GET /aggregate with a plc_id query parameter returns the
   aggregate, its cached document, cache TTL and shard.
8. GET /metrics returns the operator snapshot. POST /checkpoint
   and POST /rollback manage named checkpoints. POST /validate
   parses one frame without storing it. Unknown routes return a
   JSON 404 and malformed JSON returns a JSON 400.

## Boundaries of the task

1. Edit only src. Deterministic behavior only: same input, same
   output, every run.
2. The database schema already carries the unique key and the
   (plc_id, ts) index; the in-process store and alarm buckets must
   honor the same semantics so offline and containerized runs
   agree.
3. Every module under src must stay reachable from the cli entry
   point and genuinely used by the pipeline. Dead modules and
   unused helper implementations are not acceptable.
4. Database and Redis connections must close in finally blocks on
   every path, including driver errors.
