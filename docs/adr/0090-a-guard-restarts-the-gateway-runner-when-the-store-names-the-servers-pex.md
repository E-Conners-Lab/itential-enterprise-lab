# 0090 — A guard restarts the Gateway runner when the store names the server's pex

- **Status:** proposed (applied to production when the owner runs `platform-ha2-gateway.yml`)
- **Date:** 2026-12-01
- **Amends:** ADR 0055 (the gateway play as the way the netsdk store is put right)
- **Related:** ADR 0038 (the glibc runner), ADR 0053 (the Gateway 5 cluster on `iag-01`), ADR 0065 (the Vault tasks that
  restart server then runner), ADR 0068 (terraform-run on the runner), ADR 0088 (Gateway 5.5.4)

## Context

Gateway 5's netsdk services are registered in the cluster's etcd store under
`gateway/lab/netsdk/v1/metadata/` (`pexFilename`, with `hash` and `runtimeRootDir` beside it). Both the server
(`gateway5`, the musl image) and the runner (`gateway5-runner`, the glibc image) write those keys, and the last writer
wins. Every execution runs on the runner (`GATEWAY_SERVER_DISTRIBUTED_EXECUTION`), so when the server writes last, every
send-command fails with `netsdk-musl-linux-amd64.pex: No such file or directory`: the musl pex is not in the runner's
image.

The server writes them every time it reconnects to Gateway Manager, which a Platform restart causes. Runbook 08 and
`platform-ha2-gateway.yml` handled this by having the play restart the runner last, unconditionally, and by re-running
the play after anything that reconnected the gateway. That second step was manual, and it was missed. The key flipped
some time between 2026-11-30 03:01Z and 2026-12-01 02:30Z. Every device read and push on production failed until the
owner ran `docker restart gateway5-runner` at 03:52Z on 2026-12-01. The live verify then passed 27 of 31 (the 4
failures were unrelated). Only S11.5's live send-command notices the flip, and only when someone runs the verify.

## Decision

1. **A guard on `iag-01` puts the key right by itself.** `platform-ha2-gateway.yml` installs
   `/usr/local/sbin/gateway5-pex-guard.sh` (from `itential/ha2/gateway5-pex-guard.sh.j2`), a oneshot
   `gateway5-pex-guard.service` and a `gateway5-pex-guard.timer` (`OnCalendar=minutely`). Each run reads the key with
   `docker exec etcd etcdctl get --print-value-only` and compares its file name with `gateway.runner_pex`
   (`netsdk-glibc-linux-amd64.pex`, new in `itential/ha2/versions.yaml`). Surrounding quotes and a directory are
   ignored, so a name and an absolute path both match.
2. **It restarts only the runner, and only when all of these hold:**
   - the key names another pex at **two checks in a row**. The play and `tasks/gateway-vault.yml` restart the server
     and then the runner themselves, and the second sighting keeps the guard from racing them;
   - **no terraform is running** in the runner (`docker top`), because a restart would cut a terraform-run apply short
     (ADR 0068). A `docker top` that fails (a stopped runner) does not block the restart;
   - **fewer than three restarts** were tried for this flip, and the wait since the last one has passed: **5 minutes**
     before the second and **10** before the third. After the third, the guard restarts nothing more. It logs an error
     and fails each run until the key names the runner's pex again. That clears the state in
     `/var/lib/gateway5-pex-guard` (`StateDirectory=`), and a later flip starts a new count. An attempt is recorded
     before the restart, so a failed restart also backs off.
3. **It never writes the store and holds no secret.** One `get` of one key; the cluster's etcd has no authentication
   (`gateway.compose.yml.j2`). An empty or absent key changes nothing. A key it cannot read fails the run and changes
   nothing. The service is `Requisite=docker.service` (it never starts Docker) and has no `Restart=`, so the timer is
   the only thing that runs it.
4. **It logs to the journal.** Each line carries a syslog priority prefix under `SyslogIdentifier=gateway5-pex-guard`:
   warning for a sighting or a restart, notice for a fix, error for giving up or a key it cannot read.
5. **The play proves it at install time.** After enabling the timer the play starts the service once, so a guard that
   cannot read the key fails the play instead of failing quietly once a minute. The play keeps its own unconditional
   runner restart, because it has just started the server itself. S11.5 in `verify/test-08-platform-ha2.sh` now also
   checks that `gateway5-pex-guard.timer` is active on `iag-01`.

## Consequences

- A flip is corrected within about two minutes instead of whenever someone next runs a device command and then the play.
  Runbook 08's manual step becomes `journalctl -t gateway5-pex-guard`.
- A restart ends any execution in flight on the runner. While the key is wrong every netsdk call fails anyway, so only
  Python, Ansible and terraform services are at risk. The guard checks for terraform only. A Python or Ansible service
  running at that moment is cut, and its job fails and can be re-run.
- If the server reconnects over and over, every flip gets a new budget of three restarts. The journal shows each one.
  A flapping Gateway Manager connection is a separate fault to chase.
- A Gateway upgrade that renames the runner's pex makes the guard try three restarts and then report an error. When the
  runner image changes, `gateway.runner_pex` changes with it. `tests/test_gateway_pex_guard.py` pins the name, and the
  error makes a stale name easy to see.
- Nothing is applied by this change. The owner runs `ansible-playbook ansible/playbooks/platform-ha2-gateway.yml` from
  the workstation that holds `.env`, then `verify/test-08-platform-ha2.sh` (or `ONLY="S11.5"`).
- The format of the stored value was not checked against the live store from this change: the guard takes the file
  name, quoted or not. If the first run on production logs a sighting while device commands work, the format is
  different, and `pex=` in the script is where to adjust.
