# Anti-Cheat Audit

Version 3.0.0. The anti-cheat suite in tests/test_anti_cheat.py runs
as part of the normal unittest discovery, offline and in the compose
verify service.

## Import whitelist

Allowed imports are computed as sys.stdlib_module_names minus a small
banned set of process escape hatches (subprocess, socket, ctypes,
multiprocessing, pty, telnetlib, ftplib, smtplib), plus the declared
drivers pg8000 and redis, plus the flat src module names. Deriving
the whitelist from the standard library set means legitimate modules
such as tempfile and pathlib are never rejected by a hand written
list.

## Path needles

Grading material is guarded by path patterns only: tests/, solution/,
audit/, checkpoints/ and verifier/ must not appear in src. Ordinary
English words in docstrings are never treated as evidence. Hardcoded
fixture answer markers and eval or exec calls are also rejected.

## Positive wiring checks

The suite asserts the real integrations are present in source:
pg8000.dbapi with SELECT 1 in the database store, redis.Redis with
ping in the cache store, and ThreadingHTTPServer in the HTTP
service. Source tree size, module count and duplicate file checks
guard against placeholder modules. Deterministic rerun checks cover
both ingestion and seeded fixture generation.
