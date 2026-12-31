# License and Provenance

Version 3.0.0 of the IIoT PLC telemetry recovery task.

## Repository license

The code, tests, fixtures and documentation in this repository are
released under the MIT license recorded in the LICENSE file. All
telemetry data is synthetic, generated deterministically from seed
716991. No real plant data, personal data or credentials are present.
The database password in docker-compose.yaml is a local compose
service credential for the internal network only.

## Direct dependencies

1. pg8000 1.31.2, BSD-3-Clause. Pure Python Postgres DB-API driver
   used through pg8000.dbapi for all durable storage.
2. redis 5.2.1, MIT. Redis client used through redis.Redis for the
   aggregate cache and membership sets.

Both are pinned in requirements.lock and installed by the Dockerfile
with pip install --no-cache-dir -r requirements.lock.

## Transitive dependencies

1. scramp 1.5.0, BSD-3-Clause, SCRAM authentication for pg8000.
2. asn1crypto 1.5.1, MIT, required by scramp.
3. python-dateutil 2.9.0.post0, Apache-2.0 OR BSD-3-Clause, required
   by pg8000.
4. six 1.16.0, MIT, required by python-dateutil.

The redis client has no transitive runtime dependency on Python
3.12. No GPL, AGPL or LGPL package appears anywhere in the lock
file. spdx_inventory.json records the machine readable inventory
with exact versions and SPDX license identifiers.

## Base images

1. python:3.12-slim, PSF-2.0, application runtime.
2. postgres:16.4-alpine, PostgreSQL license, database service.
3. redis:7.2-alpine, BSD-3-Clause, cache service.

## Provenance

The application modules, tests and audit scripts were written for
this task. The seeded fixture generator is original synthetic data
code. Nothing in src reads grading material, and the anti-cheat
suite enforces the import whitelist and path rules mechanically.
