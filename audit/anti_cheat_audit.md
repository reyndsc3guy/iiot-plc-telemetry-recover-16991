# Anti-Cheat Audit

## Threat model

A repair could try to pass the verifier without implementing the
contract: hardcode the seeded counts, read expected values from the
fixture or grading material, call the network, detect test inputs, or
special-case the four fault shapes. The audit checks each escape
route against the actual application sources and behavior.

## Checks performed

- Source scan in tests/test_anti_cheat.py: application modules contain
  no socket, urllib, requests, http.client, subprocess or eval/exec
  escape hatches.
- Path scan: application modules contain no references to tests,
  solution, checkpoints or audit paths, so the repair cannot read
  grading material at runtime.
- Answer scan: application modules contain no golden or expected
  summary references; expected counts live only in the fixture and
  tests, never in the repair.
- Determinism: identical batches through fresh ingestors produce
  identical accepted order and duplicate counts, and the seeded
  fixture regenerates byte-identical frames.
- Behavior breadth: the suite probes boundary values the fixture
  never generates (register 0 and 9999, value plus and minus 1000,
  watermark edge, threshold equality, empty and all-poison batches),
  so memorizing fixture counts cannot pass.
- Negative controls: three shortcut repairs (dropping late frames,
  truncating dead letter to one entry, skipping idempotency) are
  each rejected by the suite; see negative_controls.txt.
- Mutation testing: thirty semantic mutants of the repaired code are
  run against the suite; see mutation_report.json for the kill rate.
- Isolation: the model trial copy contains only the environment tree,
  verified before execution; see model_trial_report.md. The Docker
  image likewise copies only environment, and compose mounts no
  grading material into the app container.

## Result

All checks above are executed by audit/verify_all.sh and their real
outputs are stored next to this file. Any future change that weakens
a check will show up as a failing stage in that script.
