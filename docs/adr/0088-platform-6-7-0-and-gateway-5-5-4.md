# 0088 — Platform 6.7.0 and Gateway 5.5.4 replace 6.6.1 and 5.5.3

- **Status:** accepted (owner Go 1 and Go 2, 2026-11-27; production upgraded and verified)
- **Date:** 2026-11-26
- **Amends:** ADR 0078 (Platform and Gateway pins), manifest 3.5
- **Related:** ADR 0020 (ECR images), ADR 0053 (production environment), ADR 0055 (one active Platform node), ADR 0065 (Vault)

## Context

Itential pushed two releases to the private ECR on 2026-11-11, listed on 2026-11-26 with the owner's SSO session:

- `automation-platform-config-lcm-flowai` **6.7.0** (digest `sha256:038f8ede…`, 869 MB; also tagged `6.7`, `6` and
  `6.7.0-ecm-6.7.0-fai-1.3.0-gm-1.18.8-lcm-6.7.0-1`). An untagged twin (`sha256:6b1f5e49…`) was pushed one second
  earlier; per runbook 11 the build carrying the short tags is the one pinned. Component versions, as observed in the
  long tag: Configuration Manager Enterprise 6.7.0, FlowAI 1.3.0, Gateway Manager 1.18.8, Lifecycle Manager 6.7.0.
- `automation-gateway5` **5.5.4-amd64** (digest `sha256:b0006254…`, 380 MB): Go 1.26.10 and `golang.org/x/net`
  v0.60.0 (CVE fixes), and `$GATEWAYSECRET_(...)` references in Basic-auth headers are now resolved (ENG-32510).

The 6.7.0 changelog (2026-11-11) lists upgrade actions:

- **Before:** the Redis Sentinel user needs `+subscribe` (ENG-28062); Platform now honors `audit_enabled`, default
  `false`, so `audit.log` stops unless it is set (ENG-30684).
- **During:** triggers move to Trigger Service; no trigger or automation edits; the trigger API returns 503 until the
  migration finishes (ENG-32440).
- **After:** check trigger event subscribers (ENG-30978). BullMQ Pro 7 encodes `~` and `:` in queue names (ENG-24035).

## Decision

1. Pin Platform 6.7.0 and Gateway 5.5.4 (`itential/versions.yaml`, manifest 3.5); the runner image tag moves to
   `5.5.4-…` so it is rebuilt.
2. `ITENTIAL_AUDIT_ENABLED: "true"` in the production Platform compose template and in the dev override
   (`itential/compose.override.yml`; the vendored dev compose file is not edited).
3. The Sentinel user in `itential/ha2/sentinel.conf.j2` gains `+subscribe`. That template is written only when the
   file is missing, so the three live `sentinel.conf` files are edited one Sentinel at a time (owner Go 1).
4. The upgrade follows runbook 11, with these additions:
   - The Platform is stopped before the MongoDB dump and the Proxmox snapshots of mongo-01..03, redis-01..03,
     iap-01 and iag-01, so the dump and snapshots capture one moment.
   - The trigger API on iap-01 is polled until it returns 200 (15-minute timeout) before any play that touches
     triggers. Triggers are diffed against a pre-upgrade baseline (`legacyId` to `_id`).
   - Rollback is always the same path: stop the Platform, revert the mongo and redis snapshots together, restore the
     old pins, run the plays. A rollback is triggered by any new failure compared with the pre-upgrade verify run.
   - iap-02 stays parked. Its compose file is rendered with `ansible iap-02 -m template` only, so a later manual
     start runs 6.7.0. The play is never run against it (ADR 0055).

## Consequences

- BullMQ names: server IDs (`iap-01`, `iap-02`) and the cluster name `lab` contain no `:` or `~`, so no queue
  name changes.
- Results (timings, verify output, the trigger diff) are recorded below once each gate passes.

## Results (2026-11-27, UTC)

- **Dev:** upgraded 04:24-04:40 (three plays, 0 failed); all four dev suites green; 6 triggers kept name, type,
  enabled and automation. Rollback rehearsed: VM 205 reverted to `pre-6-7`, 6.6.1 back with its triggers in 53 s,
  then re-upgraded. A VM revert restarts the dev Vault sealed; `make vault-dev` unseals it.
- **Go 1 (05:05-05:07):** `+subscribe` added to the Sentinel user on redis-01, 02, 03 one at a time; `SUBSCRIBE
  +switch-master` NOPERM before, OK after and after a second restart; master stayed redis-01.
- **Go 2 (05:31-05:39):** 3 Nov 17 jobs stuck on manual tasks cancelled first (owner). Platform stopped; dump
  `rs0-20261127T053134Z` copied to Proxmox `/root/lab-backups` (sha256 matched); snapshots `pre-6-7` of VMs
  211, 213-219. Platform play on iap-01: 51 s; trigger API answered 23 s later. Gateway play: 91 s.
- **6.7.0 change found:** `/authorization/roles` pages overlap without a sort (3 of 214 repeated, 3 missed).
  `&sort=_id` added in `tasks/roles-to-admin.yml` and `itential.yml`.
- **iap-02:** compose rendered with 6.7.0 (one-off render play); container still exited.
- **Triggers:** all 41 kept name, type, enabled and automation (Trigger Service gives new ids; the API does not
  expose `legacyId`, so matching is by name and automation).
- **Verify:** test-05 15/15 (keychain unlocked), 06b 1 known failure (S4d.3), 06d and 08 green, 06-flowai 27 passed
  with the same 4 failures as before, 09a 14 passed (S13.2c GitHub 404; S13.2d needs the AWS VPN, down). No new failure.
- **Lessons:** the MCP checks (S4.7, 7b, 7d, S4c.6) fail whenever the verify runs over SSH, because the MCP client
  keeps its Vault login in the macOS keychain, locked over SSH. The audit flag changes nothing visible here: the lab
  never wrote an audit.log file (console logging). `make prod-snapshot MODE=save` was skipped this time.
