# IIoT PLC Telemetry Recovery 16991

Version 3.0.0. A fault diagnosis and recovery task for a PLC edge
gateway ingestion pipeline, rebuilt around real infrastructure:
Postgres 16.4 through the pg8000 driver, Redis 7.2 through the redis
client, and a ThreadingHTTPServer HTTP service, all orchestrated by
Docker Compose on an internal network.

## What is being repaired

Four coupled faults break frame conservation on the gateway:
out-of-order frames are dropped, poison frames abort the batch,
checkpoint replay duplicates stored frames and aggregates, and alarm
history excludes its window edges while treating threshold equality
as safe. The repair lives entirely under src, a flat module tree
entered through python3 -B -m cli with PYTHONPATH set to src. The
full contract, including frame fields, diagnostic codes, watermark
edges, checkpoint semantics, alarm boundaries and HTTP endpoints,
is specified in instruction.md.

## Layout

1. src holds the application modules: frame parsing and validation,
   watermark tracking, ingestion, checkpoint storage, alarm history,
   Postgres and Redis stores, health probing, the HTTP service, the
   pipeline and the command line entry point.
2. db/init/001_schema.sql is the single schema file. It creates the
   telemetry_frames table with primary key (plc_id, seq_no),
   dead_letter_frames, checkpoints, alarm_history with a (plc_id, ts)
   index, and plc_aggregates.
3. fixtures holds the deterministic seeded frame generator used by
   the tests, seed 716991 with 32 PLCs and 8000 frames.
4. tests holds offline contract tests, platform tests, live
   integration tests and anti-cheat guards.
5. solution holds the reference patch, the alternative
   implementation patch and solve.sh, which applies the reference
   patch by default and the alternative patch when ALT=1 is set.
6. milestones and checkpoints describe the four stage repair path,
   and audit holds the verification scripts and measured reports.

## Running

Offline, with no database or cache configured, the rehearsal and
the test suite run directly:

    PYTHONPATH=src:fixtures python3 -B -m cli rehearsal
    PYTHONPATH=src:fixtures python3 -B -m unittest discover -s tests -v

The live suite skips itself offline. With Docker Compose, the full
stack including live Postgres, Redis and HTTP verification runs as:

    docker compose up -d db cache api
    docker compose run --rm verify

The verify service waits for healthy db, cache and api services,
then runs the unittest suite directly against the bind mounted src
with REQUIRE_LIVE_INFRA=1, so the live integration tests exercise
real database rows, real Redis keys with TTLs and real HTTP calls.
The api service bind mounts src read only, so repaired code is
served without rebuilding the image. The solve service mounts only
src read write for repair sessions inside the compose network.

## Dependencies and licensing

requirements.lock pins pg8000 1.31.2 (BSD-3-Clause) and redis 5.2.1
(MIT) plus transitive dependencies scramp, asn1crypto,
python-dateutil and six. No GPL, AGPL or LGPL dependency is present.
spdx_inventory.json records every package and license, and
LICENSE_AND_PROVENANCE.md records provenance. All telemetry data in
this repository is synthetic.

## Verification evidence

The audit directory records measured local results: baseline failure,
reference and alternative implementation passes, mutation testing,
negative controls, milestone replay, compliance scanning and
SHA256SUMS over the repository. Live compose evidence is produced by
running the verify service in the compose environment described
above.
