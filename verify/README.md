# verify/ — integration tests, one per service

`verify/run.sh` executes every `test-*.sh` and writes a timestamped log to
`verify/results/`. Results are committed: they are the evidence a phase is done.

Dev-tier scripts are the exception (ADR 0063): a script with the word `dev` in its name after
the test number (the dev tier's, deleted with it by ADR 0089) is never selected by
`verify/run.sh` or `make verify`; none is left. `verify/run.sh --list` prints the
selection without running anything.

Tests that need a live AWS deployment are opt-in (PID S13): `test-13a-aws-vpn.sh` (production, ADR 0070) does
nothing unless `AWS_VPN=1`, and neither do the AWS VPN agent checks of `test-06-flowai.sh` (S4d.5l-o: cloud-status,
tunnel-diagnostics and their twins), which print `SKIP` with the reason. Those are the only skips, and they depend on
the flag, never on whether a target answers: with `AWS_VPN=1` and nothing deployed, they fail.

Rules (from the kickoff brief):
- A test proves **integration**, not liveness. "NetBox returns the reserved IP",
  "Prometheus scrapes a device over SNMPv3", "Oxidized pulled a config" — not "port open".
- Fail loud. A test that cannot reach its target exits non-zero; it never skips.
- Discovery (`discover.sh`) is read-only and also records to `results/`.
