# 0094 — EVE-NG grows to 168 GB and a 350 GB disk for design-lab

- **Status:** proposed. The disk part can be applied at any time; the RAM part stops every EVE-NG lab and needs the
  owner's go at apply time
- **Date:** 2026-12-01
- **Amends:** `docs/resource-budget.md` sections 1-3 and 5 (PID amendments 1.56 and 1.57)
- **Related:** ADR 0063 and ADR 0089 (the dev stack's 44 GB, given back), ADR 0084 (the scratch lab's loan from the
  firewall reservation), ADR 0091-0093 (design-lab's range, Vault subtree and EVE-NG account)

## Context

The owner's separate design-lab project builds one disposable EVE-NG lab per design. Its Prototype-0 lab is 7 C8000v
and 2 vEOS. That is 36 GB at C8000v's 4 GB KVM minimum, which is still assumed (its V-03), or 50 GB at this
repository's 6 GB. Its walking skeleton is 16 GB.

Today VM 300 has 128 GB and the node ceiling inside it is 115 GB. Running are the enterprise lab without firewalls (73
GB), the scratch lab (18 GB) and the EVE-NG host (~6 GB): 97 GB. Adding 36 GB gives 133 GB, which does not fit.
design-lab's own budget check refuses with exactly that sum (its LAB-03).

On Proxmox the plan was 256 GB of the 300 GB ceiling: deleting the dev stack gave back 44 GB (ADR 0089).

design-lab's spec 05 also asks for at least 150 GB free on EVE-NG's disk for node overlays (its V-01). VM 300's disk is
200 GB. Discovery measured 39 GB used on 2026-09-06; today's figure is not measured from this change.

## Decision

1. **VM 300 RAM 128 -> 168 GB.** That is 40 of the 44 GB of Proxmox headroom. The Proxmox plan becomes 296 of the
   unchanged 300 GB ceiling, with 4 GB of headroom left.
2. **The node ceiling inside EVE-NG is 155 GB, in two shares.**
   - This repository's labs keep 115 GB, the old ceiling. `tests/test_topology.py`, `tests/test_skills_lab.py` and
     verify S3.7 still hold them to it, so a topology that grows into design-lab's space fails the build.
   - design-lab gets 40 GB. It checks every deploy live against the whole ceiling and the nodes actually running (its
     spec 05), never against a static figure.
3. **The 13 GB gap stays.** VM RAM minus ceiling is 13 GB (128 - 115 before, 168 - 155 now). design-lab reads EVE-NG's
   total from `/api/status` and subtracts this gap (its `eve_reserved_gb`). `tests/test_eve_capacity.py` holds the gap,
   the shares and design-lab's three planned labs against what runs today.
4. **VM 300 disk 200 -> 350 GB** (300 GB until Part A's first measurement, below). The thin allocation becomes
   1,385 of 1,500 GB; usage, not allocation, is what the 80 % alert watches. 350 GB leaves at least 150 GB available
   while at most 175 GB is used (ext4 keeps 5 % for root): the procedure measures that first and stops if it is not
   so.
5. **Order (PLAN-07):** first the disk, online, with no downtime. Then the RAM, in one owner-approved window: alerts
   silenced, every lab stopped with its own tooling, the VM shut down, resized, started, the labs restarted, verified,
   and the silence lifted. The labs never run while the VM's memory changes. A failed step leaves the VM at its old
   size with its labs stopped, which the same tooling restarts.
6. **The first lever in section 5 is now "give design-lab's 40 GB back"** (168 -> 128 GB), before any other trim.

## Consequences

- design-lab's Prototype-0 fits beside today's labs: 133 of 155 at 4 GB C8000v, 147 at the 6 GB fallback. The
  walking skeleton needs 113.
- With the firewall track on (`lab.firewalls: true`, scratch lab deleted, 111 GB), a 36 GB design lab still fits (147)
  but the 50 GB fallback does not (161). design-lab then refuses with the list of running labs and waits; it never
  stops another lab.
- Proxmox headroom drops to 4 GB. Anything new on Proxmox pulls a lever first, and the first lever undoes this.
- VM 300 at 168 GB is more than one socket's share of the host's 314 GB, so it spans both NUMA nodes. It already spans
  both sockets' cores. Nothing measured says idle lab nodes care; design-lab's V-01 and V-05 timings are where it would
  show.
- PID eval E10 (`qm config` against this budget) fails between merging this and applying it. Apply first, then merge;
  or apply right after merging.
- Shrinking back is `qm set 300 --memory 131072` in the same kind of window. The disk does not shrink; its unused
  allocation costs nothing on a thin pool.

## Alternatives considered

- **160 GB (ceiling 147).** 8 GB more Proxmox headroom, but the 6 GB-fallback lab (147) would then need the scratch lab
  stopped during design runs (design-lab's plan, P-4).
- **No growth: stop the scratch lab or part of the enterprise lab for every design run.** That is the operational lever
  the dev stack used. Every design session would then depend on the owner stopping production's test labs; design-lab
  never stops another lab itself.
- **A second EVE-NG VM for design-lab.** Clean isolation, but a second EVE-NG Pro licence and a second management
  bridge, for a single-user study lab.

## Applying it (owner, from the Mac Mini that holds `.env`, NordVPN off)

Nothing here has been run. Part A changes no running state you depend on. **Part B stops every EVE-NG lab,
the enterprise lab included: run it only with your go, in a window you choose.**

### Part A: the disk (online, any time)

1. Measure (read only). Go on only if `/` shows **at most 175 GB used** (otherwise 350 GB leaves less than 150 GB
   available: stop and change the size first), and the thin pool's `data_percent` leaves room for 150 GB more usage
   under the 80 % alert. Note the disk's key, whether `balloon:` is set, and what `findmnt` says `/` is.

   ```bash
   ssh root@192.168.68.161 'qm config 300 | grep -E "^(memory|balloon|numa|scsi[0-9]|virtio[0-9]|sata[0-9]|ide[0-9]):"; lvs pve/data -o lv_name,lv_size,data_percent; free -g'
   ssh root@192.168.68.240 'df -BG /; findmnt -no SOURCE,FSTYPE /; lsblk -o NAME,SIZE,TYPE,MOUNTPOINT'
   ```

   **Measured 2026-12-01:** the disk is `virtio0` (`local-lvm:vm-300-disk-0`, 200G) and no `balloon:` is set; the
   thin pool is 31.46 % used of 1.6 TB, so even 150 GB more usage stays near 41 %; the host has 89 GB available.
   Inside EVE-NG, `/` is ext4 on LVM (`ubuntu-vg/ubuntu-lv` on `/dev/vda3`, 198G), 195G with **150 GB used** and
   36 GB available. That is above the 145 GB the planned 300 GB allowed (it would leave about 130 GB available), so
   the size became 350 GB.

2. Grow the virtual disk to 350 GB (an absolute size, so a repeat changes nothing):
   `ssh root@192.168.68.161 qm resize 300 virtio0 350G`
3. Grow the partition, the physical volume and the logical volume with its ext4 file system, online. `growpart` is
   from cloud-guest-utils; `parted /dev/vda resizepart 3 100%` does the same:
   `ssh root@192.168.68.240 'growpart /dev/vda 3 && pvresize /dev/vda3 && lvextend -r -l +100%FREE /dev/ubuntu-vg/ubuntu-lv'`
4. Check: `ssh root@192.168.68.240 df -BG /` shows **at least 150 GB available** (about 175 GB at today's use).

### Part B: the RAM (every lab stops; your go at apply time)

1. Go/no-go. Nothing depends on the labs right now (no AWS VPN window, no demo, no eval run). On Proxmox,
   `ssh root@192.168.68.161 free -g` shows **at least 45 GB available** (40 GB plus a margin).
2. Silence alerts for 90 minutes, so the tunnel-down and fabric-BGP outage loops (ADR 0072, 0073) do not open
   ServiceNow incidents and Work Center cards. In Alertmanager (`https://alertmanager.lab.internal`), choose New
   silence with matcher `alertname=~".+"` and comment "ADR 0094 EVE-NG resize".
3. Stop every lab with its own tooling, and confirm every node is stopped:

   ```bash
   set -a; . ./.env; set +a
   .venv/bin/python eve/build.py --topology topology/skills-lab.yaml stop
   .venv/bin/python eve/build.py stop
   .venv/bin/python eve/build.py status
   ```

4. Shut VM 300 down, set the memory and start it again. Step A1 showed no `balloon:` line (2026-12-01); if one
   appears, add `--balloon 172032` to the `qm set`, so the minimum rises with the maximum.

   ```bash
   ssh root@192.168.68.161 'qm shutdown 300 --timeout 600 && qm set 300 --memory 172032 && qm config 300 | grep -E "^(memory|balloon):" && qm start 300'
   ```

5. Once EVE-NG answers, check that `ssh root@192.168.68.240 free -g` shows about 165 GB total, and that the web UI
   shows the licence (to 2027-04-15) and `pnet1` up.
6. Start the labs again and verify:

   ```bash
   .venv/bin/python eve/build.py start
   .venv/bin/python eve/build.py --topology topology/skills-lab.yaml start
   verify/test-04-topology.sh
   ONLY="S11.5" verify/test-08-platform-ha2.sh
   ```

   The C8000v routers take about 15 minutes to answer.

   S3.2c checks that every router that carries IPsec came back with its licence level. When this part was applied
   (2026-12-02), dc1-wan01, dc1-wan02 and br2-wan01 came back with an empty level (runbook 04), and br1-wan01's
   tunnels stayed down until `.venv/bin/python eve/build.py push-configs --only dc1-wan01 dc1-wan02 br2-wan01`
   re-pushed them. Run test-04 with the repo's `.venv` first on PATH (the script now does that itself).
7. Expire the silence. E10 (`qm config` against `docs/resource-budget.md`) now matches.

Rollback, in the same kind of window: steps B2 to B7 with `--memory 131072`.
