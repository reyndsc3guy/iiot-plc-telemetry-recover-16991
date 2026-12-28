# Industrial IoT PLC Telemetry Recovery

Fault modes, boundary invariants and clean recovery guarantees come
first in this repository. It is a Harbor task environment where four
coupled ingestion faults in a PLC edge gateway pipeline must be
diagnosed and repaired together: out-of-order frame drops, poison-pill
batch stalls, checkpoint replay duplicates and unindexed alarm history
lockups.

## The invariants that must hold

- Frame conservation: accepted + dead_lettered + duplicates equals the
  input total on every batch, with no silent drops.
- Failure isolation: one corrupt frame is quarantined to dead letter
  with a diagnostic code and never stalls healthy frames.
- Idempotent recovery: replaying a checkpoint window after a crash
  inserts zero duplicates and leaves aggregates unchanged.
- Rollback safety: checkpoint rollback restores frames and aggregates
  together, never one without the other.
- Inclusive boundaries: watermark edge, register and value limits,
  alarm window edges and threshold equality all behave inclusively as
  specified in instruction.md.

## Layout

- environment/app: the five core modules plus a lazy FastAPI shell.
  The baseline ships with the four faults live so the verifier fails
  before repair.
- environment/db/schema.sql: Postgres 16 schema with the unique
  (plc_id, seq_no) key and the (plc_id, ts) alarm index.
- environment/fixtures/seed_data.py: deterministic synthetic fixture,
  seed 716991, 32 PLCs, 8000 frames with injected faults and arrival
  jitter, plus fixture-side expected counts and aggregates.
- environment/tools/harness.py: offline end-to-end harness printing
  JSON parity metrics using only the standard library.
- solution: solve.sh plus two independent repairs, reference.patch
  (reorder heap, dict upsert, bisect alarm index) and alt_impl.patch
  (sort-at-end batches, seen-set store with derived aggregates,
  dict-of-lists alarm index).
- tests: behavior tests and anti-cheat tests, runnable with unittest
  or pytest.
- milestones and checkpoints: M1 to M4 dependency graph, per-milestone
  checkpoints and a trace log.
- audit: verification, mutation testing, negative controls, milestone
  replay, model trial, compliance scan and checksums.

## Running locally

The core is pure standard library, so no install is needed offline:

    python3 -m unittest discover -s tests -v
    bash solution/solve.sh
    python3 environment/tools/harness.py
    bash audit/verify_all.sh

The first command fails on the unmodified baseline by design. After
solve.sh applies the reference repair, the suite passes and the
harness reports parity over the 8000 seeded frames.

## Running containerized

    docker compose up --build

Two containers: the app on python:3.12-slim as a non-root user and
Postgres 16 on postgres:16-alpine, capped at 2 vCPU and 1.5 GB total,
on an internal network. The app image copies only environment; tests,
solution, checkpoints and audit are never mounted into the solve
container. Local verification for this delivery ran offline in a
sandbox without Docker; the Dockerfile and compose file are provided
for containerized reproduction and no container timings are claimed.

## Provenance

All code, prose and fixture data are original and synthetic. Zero real
plant data, zero personal data, zero credentials. Dependencies are
pinned permissive-license packages only; see LICENSE_AND_PROVENANCE.md
for the SPDX table and the AI training and evaluation grant.
