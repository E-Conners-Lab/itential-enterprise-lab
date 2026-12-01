# 0089 — The dev stack is retired; production is the only Platform

- **Status:** accepted (owner, 2026-11-30); the VMs deleted 2026-12-01 (owner's approval)
- **Date:** 2026-11-30
- **Supersedes:** ADR 0063 (the dev stack `itential-dev` and the Containerlab host `clab`, with both amendments)
- **Amends:** ADR 0070 decision 7 (its last sentence: dev-first no longer remains for any Itential work), PID S10
  criteria 6-12 and S12 (amendment 1.55)
- **Related:** ADR 0029 (tofu state on the workstation), ADR 0053 (VM 205's first retirement, S11.8), ADR 0065 (the dev
  tier's own Vault), ADR 0080 (svc-copilot on production), ADR 0085 (change requests for person-started AWS VPN changes)

## Context

ADR 0063 brought VM 205 back as `itential-dev` (10.100.0.65, alias `mcp-dev`), a Platform Copilot could write to, and
built VM 230 `clab` (10.100.0.224) for its devices: the Containerlab topology `dev`, routed on 10.100.2.0/24 with its
in-band on 10.100.3.0/24, later joined by `clab-rtr1`'s AWS twin. ADR 0070 (2026-10-04) moved the AWS VPN to production
and sent AWS work straight there; dev-first stayed only for other Itential work.

On 2026-11-30 the owner dropped the separate dev stack: production is used for everything. Both VMs were stopped and
set to `onboot=0` the same day. On 2026-12-01, with the owner's approval, both were **deleted**: VM 205 and VM 230,
their disks and VM 205's snapshot `pre-6-7`. The dev Vault on VM 205 went with it, and with it the dev tier's `aws/*`
entries and the clab twin's key.

Production needs nothing from them. On 2026-12-01 (UTC) the whole AWS VPN cycle ran from production through its MCP
server with both VMs off:

| Step | Job | Change request | Outcome |
|---|---|---|---|
| Deploy AWS VPN | `350b68bc6f2a40cfa7e9441e` | CHG0030027 | deployed |
| Hand Off AWS VPN | `12e09766be8d4f338eaa98f7` | CHG0030029 | handed off. An earlier attempt, CHG0030028, stopped at the AWS-monitor readiness gate; nothing was pushed |
| Verify AWS VPN | `4cb0067a3cb34a4db87aac6f` | - | passed: router, data plane, AWS monitor up |
| Tear Down AWS VPN | `d65fe4b4b62147f5a42955fb` | CHG0030030 | final status: nothing deployed |

## Decision

1. **The dev stack is retired.** That is `itential-dev` (VM 205) and `clab` (VM 230) with topology `dev`, `clab-rtr1`
   and the AWS twin. Production (S11, `itential/ha2/versions.yaml`) is the only Platform. Every Itential change goes
   straight to it: workflows, agents, Gateway services, AWS work. The safety net is ADR 0070 decision 7's, unchanged:
   tests first, a Work Center approval for every write, a production snapshot compare with an allow-list for what a
   change adds, and for person-started AWS VPN changes a ServiceNow change request (ADR 0085).
2. **Their addresses are released, and nothing can re-create them.**
   - 10.100.0.65 and 10.100.0.224 are released the way the plan releases an address: their rows leave
     `topology/ipam.yaml`, `netbox-seed.yml` deletes the reservations, and `oob-gw`'s resolver stops answering for
     `itential-dev`, `mcp-dev` and `clab`.
   - 10.100.2.0/24 and 10.100.3.0/24 leave `prefixes` for a new `released_prefixes` list. `netbox-seed.yml` deletes each
     listed prefix (by name only: other plays own the in-band prefixes), and `oob-gw.yml --tags routes` now removes the
     route to the clab mgmt /24 (`61-lab-routes.yaml` and `ip route del`, never `netplan apply`).
   - `netbox-vms.yml` stops listing both VMs, so its prune deletes their NetBox records.
   - `tofu/itential` and `tofu/clab` are deleted, with `make plan-itential` and `make plan-clab`. Their state lives on
     the workstation (ADR 0029), where a plan now wants to re-create the deleted VMs; the owner's cleanup is below.
   - `docs/resource-budget.md` drops both rows: the plan is 79 vCPU / 256 GB / 1,235 GB against the unchanged
     108 / 300 / 1,500 ceilings, 44 GB of RAM headroom again.
3. **Nothing builds, verifies or sends work to the dev stack.**
   - `make up` no longer runs `phase-itential` and `phase-flowai`, which have built the dev stack since ADR 0063.
   - Every dev target refuses with a pointer to this ADR (`dev-retired`): `phase-itential`, `phase-flowai`,
     `dev-stack`, `clab-dev`, `netbox-token-dev` and `vault-dev`. Their recipes stay readable, but none runs.
   - The dev tier's live verifies are deleted, with `make verify-dev`: `test-05b-dev-copilot.sh` (S12),
     `test-12a-clab-dev.sh` (S10.6-S10.12), `test-09a-vault-dev.sh` and `test-16-netclaw-dev.sh`. Production's own
     verifies (`test-09a-vault.sh`, `test-16-netclaw.sh`, the rest of `make verify`) are unchanged.
   - `clab-rtr1` leaves `aws_vpn.targets` (its window had been closed since ADR 0070) and `revert_push.targets`, and
     `config-push-revert` stops binding its password (`lab-automation-password` as `LAB_EDGE_PASSWORD_CLAB_RTR1`).
     Regenerated, Push Configuration with Revert Timer stops offering it and the two Tear Down workflows stop carrying
     its row; nothing else in any workflow changes. Production's Gateway never reached it: `clab`'s DOCKER-USER
     allowlist admitted only `itential-dev`, the host and the home LAN. `make twin-key` and
     `scripts/twin-key-to-vault.py`, which wrote its key to the dev Vault, are deleted. Its entry is kept, verbatim, as
     `tests/fixtures/clab-rtr1.yaml`: it is the only target without an AWS deployment of its own, and the workflows
     still carry that path, so the tests that prove it now read the fixture.
   - `itential/versions.yaml` `dev:` and `clab/versions.yaml` carry `retired: "2026-11-30"` and `deleted: "2026-12-01"`.
     `tests/test_dev_stack_retired.py` holds all of the above.
4. **The rest of the recipe stays dormant for one more PR.** The dev overlay (`vars/itential-dev.yml` and the
   `| default(<production>)` reads in the shared plays), the dev-only plays (`clab-host.yml`, `clab-dev.yml`,
   `netbox-token-dev.yml`, `vault-dev.yml`), `clab/`, the dev keys in `.env.example` and their tests stay as they are.
   None of it can reach a machine: the targets refuse, the inventory has no dev host, and no tofu module is left.
   Removing the overlay touches task files production's replay runs, so it gets its own PR with its own tests. Until
   then `tests/test_dev_stack.py` keeps proving the dormant overlay cannot change production's defaults.

## Consequences

- **Phase 12 loses its host.** The planned Containerlab CI tier (PID S10.1-S10.5, the cEOS twin) was to run on `clab`.
  It must decide again where it runs (a rebuilt `clab`, a CI runner, or EVE-NG) before it starts.
- **There is no sandbox.** Nothing is proven on a second Platform first any more. A change that cannot be tested
  offline is tested on production, behind the safety net of decision 1.
- **What stays on production:** `svc-copilot` and the `copilot-readonly` group. `platform-describe` (ADR 0080) logs in
  as `svc-copilot`. The dev side of it (its `copilot-builders` group, the dev MCP server `mcp-dev`) went with VM 205.
- **Production's `svc-copilot` boundary has no live verify any more.** S12.7 (its roles stay inside the oracle, it is
  refused a delete and the inventory nodes, no `.env` credential in what it can read) ran only as the `PROD=1` half of
  `test-05b-dev-copilot.sh`, after the dev half, so it went with the script. The role oracle and its unit tests
  (`tests/test_copilot_access.py`) remain. A production-only verify of that boundary is a follow-up.
- **Upgrades** (runbook 11) go to production directly; its dev-first step stays as the record of 6.6.0 and 6.6.1.
- **No snapshot to roll back to.** VM 205's `pre-6-7` snapshot was deleted with it, so a rollback rehearsal for a
  Platform upgrade has no second Platform to run on any more.
- **The dev Vault** (`/opt/vault-dev` on `itential-dev`) is gone with VM 205. By ADR 0070 decision 2 it held only
  dev-tier secrets: no key or password was ever moved between Vaults.
- **GitHub:** measured 2026-11-30 (`gh api repos/E-Conners-Lab/cloud-devops-pipeline/keys`), the repository holds only
  the `itential-gateway-prod` and `itential-gateway-cloud` deploy keys. The dev tier's key is already gone.
- **The owner still has to:**
  1. ~~Confirm in AWS IAM that `itential-terraform` holds only production's access key.~~ **Done 2026-12-01:** it holds
     only production's key. ADR 0070 step 6 had deleted the dev tier's key; its leftover description tag, pointing at the
     dev Vault's `lab/data/aws/terraform`, was removed with `untag-user`.
  2. Delete the NetBox user `itential-dev` and its view-only token (`NETBOX_DEV_RO_TOKEN`, made by
     `netbox-token-dev.yml`). It is a working credential for production NetBox, and its only consumer is deleted.
  3. Clean up the tofu state on the workstation that holds it (ADR 0029). Do this before pulling this change, while the
     modules are still there. In `tofu/itential`, copy `terraform.tfstate` somewhere outside the repo, then run
     `tofu state rm proxmox_virtual_environment_vm.itential`. In `tofu/clab`, do the same with
     `proxmox_virtual_environment_vm.clab`. Each module owns exactly that one resource. Then `tofu state list` should
     print nothing. After the pull, the untracked leftovers in those two folders can go: the emptied state, its
     backups, `.terraform/` and `terraform.tfvars`. Nothing here talks to Proxmox.
  4. Apply the release once, with `.env` loaded as the Makefile's `load_env` does, from `ansible/`:
     `ansible-playbook playbooks/netbox-seed.yml` (the two reservations and both prefixes),
     `ansible-playbook playbooks/netbox-vms.yml` (the two VM records) and
     `ansible-playbook playbooks/oob-gw.yml --tags dns,routes` (the names and the route; no interface bounce).
