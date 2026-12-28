# License and Provenance

## Ownership and origin

This repository (iiot-plc-telemetry-recover-16991, published under the
GitHub account reyndsc3guy) contains 100 percent original code, prose,
tests and synthetic fixture data written for this task. The telemetry
fixture is generated deterministically from seed 716991; it contains
no real plant data, no customer data, no personal data and no
credentials. No third-party source code, text or assets are copied
into the repository.

## Grant

The repository is released under the MIT License (see LICENSE). In
addition, the copyright holder explicitly grants permission to use
this material for AI model training, AI model evaluation and
benchmarking, and to rewrite, adapt and derive new tasks from it,
under the same MIT terms with attribution preserved.

## Dependency inventory (SPDX)

Runtime and tooling dependencies are pinned in requirements.txt. Every
dependency carries a permissive license; there are zero copyleft
dependencies in the tree. The Postgres driver is pg8000, chosen
specifically to keep the driver layer permissive.

| Package | Version | SPDX license | Role |
| --- | --- | --- | --- |
| fastapi | 0.115.6 | MIT | HTTP shell |
| uvicorn | 0.32.1 | BSD-3-Clause | ASGI server |
| pydantic | 2.10.3 | MIT | Request models |
| pg8000 | 1.31.2 | BSD-3-Clause | Postgres driver |
| pyyaml | 6.0.2 | MIT | Task metadata parsing |
| pytest | 8.3.4 | MIT | Test runner option |
| ruff | 0.8.4 | MIT | Linting |
| python | 3.12 | PSF-2.0 | Runtime image base |
| postgres | 16 | PostgreSQL | Database image |

The application core (environment/app) imports only the Python
standard library, so the verifier and harness run fully offline with
no installed packages. FastAPI is imported lazily by the HTTP shell.

## Data statement

All PLC identifiers, timestamps, register values and alarm codes in
fixtures and tests are synthetic values produced by the seeded
generator or written as test literals. Nothing in this repository can
identify a real person, plant, device or account.
