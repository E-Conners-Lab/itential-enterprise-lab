# Resource budget

Phase 1 deliverable. Cost is a design input: every VM and every EVE-NG node is
counted here before it exists, and `verify/` compares `qm config` on the host
against this file (PID eval E10). Amend this file in the same PR as any
sizing change.

## 1. Ceilings

| Resource | Host | Ceiling | Rule |
|---|---|---|---|
| vCPU | 72 threads (2x Xeon Gold 6154) | **108 vCPU allocated** | 1.5:1 oversubscription (kickoff) |
| RAM | 314 GB usable | **300 GB allocated** | leaves ~14 GB for the Proxmox host, ZFS-free page cache and KSM churn; raised from 280 GB by the owner when the dev stack returned (ADR 0063), and to 300 GB for 4 GB vEOS on `clab` (2026-09-17) |
| Disk | `local-lvm` thin pool 1.6 TB, `pve-root` 96 GB | **thin allocation <= 1.5 TB; alert at 80 % *data* usage** | thin-provisioned, so allocation may exceed usage; usage is what pauses VMs. Raised from 1.4 TB by ADR 0063: the usage alert is the real guard, the allocation ceiling is bookkeeping |
| EVE-NG internal | 24 vCPU / 168 GB given to VM 300 | nodes sized so that summed RAM <= 155 GB: 115 GB for this repository's labs, 40 GB for design-lab (section 3b) | EVE-NG oversubscribes CPU freely; RAM is the real limit (KSM helps but is not counted). 128 GB / 115 GB until ADR 0094 |

Already allocated before this project (discovery §1): 28 vCPU, 136 GB, 264 GB
disk (VM 110 NetBox and VM 300 EVE-NG).

## 2. Proxmox VMs

| VM | Phase | OS / image | vCPU | RAM (GB) | Disk (GB) | Notes |
|---|---|---|---|---|---|---|
| 300 `eve-ng` (existing) | - | EVE-NG Pro 6.5 | 24 | 168 | 350 | grown 128 -> 168 GB RAM and 200 -> 350 GB disk for design-lab (ADR 0094, section 3b); internal budget in section 3 |
| 110 `netbox` (existing) | 2 | Ubuntu 24.04 | 4 | 8 | 64 | unchanged (assumption 17); gains a `vmbr1` NIC |
| `oob-gw` | 2 | Ubuntu 24.04 cloud | 1 | 1 | 16 | NAT + forwarding resolver + NTP; 16 GB because clones inherit the template disk |
| `k3s-01` | 3 | Ubuntu 24.04 cloud | 4 | 12 | 80 | 30 GB OS + 50 GB Longhorn |
| `k3s-02` | 3 | Ubuntu 24.04 cloud | 4 | 12 | 80 | |
| `k3s-03` | 3 | Ubuntu 24.04 cloud | 4 | 12 | 80 | |
| `nios` | 13 | NIOS 9.0.8 IB-V825 | 2 | 16 | 150 | vendor minimum for IB-V825 with the resizable image |
| `ddi-fallback` | 11 | Ubuntu 24.04 cloud | 2 | 2 | 20 | BIND9 + Kea containers, host networking |
| `panorama` | 13 | Panorama 11.1 | 8 | 16 | 141 | 81 system + 60 log disk; Management Only mode accepted; **lever 2 pulled with ADR 0053 (24 -> 16 GB)**. Vendor floor is 16/64, EVE-NG and community run 8/16 (manifest 2.2) |
| `iap-lb` | 8 | Ubuntu 24.04 cloud | 1 | 1 | 16 | nginx in front of the two Platform nodes (ADR 0053) |
| `iap-01` | 8 | Ubuntu 24.04 cloud | 4 | 8 | 60 | Platform 6.5.2 container, node 1 |
| `iap-02` | 8 | Ubuntu 24.04 cloud | 4 | 8 | 60 | Platform 6.5.2 container, node 2 |
| `mongo-01` | 8 | Ubuntu 24.04 cloud | 2 | 4 | 40 | MongoDB 7.0 replica set rs0 |
| `mongo-02` | 8 | Ubuntu 24.04 cloud | 2 | 4 | 40 | MongoDB 7.0 replica set rs0 |
| `mongo-03` | 8 | Ubuntu 24.04 cloud | 2 | 4 | 40 | MongoDB 7.0 replica set rs0 |
| `redis-01` | 8 | Ubuntu 24.04 cloud | 1 | 2 | 16 | Redis 7.4 + Sentinel |
| `redis-02` | 8 | Ubuntu 24.04 cloud | 1 | 2 | 16 | Redis 7.4 + Sentinel |
| `redis-03` | 8 | Ubuntu 24.04 cloud | 1 | 2 | 16 | Redis 7.4 + Sentinel |
| `iag-01` | 8 | Ubuntu 24.04 cloud | 4 | 6 | 60 | Gateway 5 cluster (gateway5, etcd, runner) |
| `tools-01` | 8 | Ubuntu 24.04 cloud | 4 | 8 | 40 | MCP server, Ollama (in-lab model) |
| **Total** | | | **79** | **296** | **1,385** | dc01 removed (ADR 0050), Panorama 16 GB (lever 2), the eleven S11 VMs added and VM 205 retired at S11.8 (ADR 0053); `itential-dev` (VM 205) and `clab` (VM 230), added by ADR 0063, deleted 2026-12-01 (ADR 0089): -16 vCPU / 44 GB / 220 GB; EVE-NG grown for design-lab (ADR 0094): +40 GB / +150 GB |
| Ceiling | | | 108 | 300 | 1,500 | VMs only; the 200 GB `/srv/images` thin LV takes the pool's allocation to 1,705, which only thin provisioning allows: disk is thin, usage decides (section 1) |
| **Headroom** | | | **29 vCPU** | **4 GB** | plan; the dev stack's deletion (ADR 0089) gave back the 44 GB its two VMs held, and 40 of them went to EVE-NG for design-lab (ADR 0094). The ceiling stays at the owner-approved 300 GB |

RAM is the binding constraint. The plan sums to **296 GB against the 300 GB ceiling** (256 GB until ADR 0094 grew
EVE-NG by 40 GB for design-lab): the eleven production VMs
of ADR 0053 are in, VM 205 came out when S11.8 retired the dev-stack (2026-09-10), came back as `itential-dev`
(ADR 0063, 2026-09-16) because Copilot needed a sandbox that was not production, and went again with `clab` when
the dev stack was deleted (ADR 0089, 2026-12-01). The owner had raised the ceiling from 280 to 296 GB to hold the
sandbox, and to 300 GB when the `clab` VM grew 16 -> 20 GB for 4 GB vEOS switches (2026-09-17); it stays there. Measured on the hypervisor
**2026-09-11: 17 VMs running, 67 vCPU, 222 GB** — `eve-ng`, `netbox-prod`, `oob-gw`, the three k3s nodes and
the eleven production VMs; `itential-dev` and `clab` added 44 GB until they were deleted (ADR 0089). The
firewall-track VMs (`nios`, `panorama`, 32 GB) are inside the total. The 4 GB of headroom left after ADR 0094 is
thin: anything new on Proxmox pulls a lever in section 5 first, the first of which now gives design-lab's 40 GB back.
The host has 314 GB usable and two sockets, so VM 300 at 168 GB spans both NUMA nodes (it already spans both sockets'
cores); nothing measured says that matters for idle lab nodes, and V-01 below is where it would show.

## 3. EVE-NG internal budget (inside VM 300: 24 vCPU / 168 GB)

Node sizes are the manifest's "Lab" values. CPU inside EVE-NG is
oversubscribed on purpose (idle lab nodes use little CPU); the PAN-OS boot-storm
drill (PID E3) is what proves the CPU figure is survivable.

| Node | Image | Count | vCPU each | RAM each (GB) | vCPU total | RAM total (GB) |
|---|---|---|---|---|---|---|
| `dc1-fw01/02`, `br1-fw01`, `br2-fw01` | `pa-vm` 11.1 | 4 | 4 | 8 | 16 | 32 |
| `dc1-wan01/02`, `br1-wan01`, `br2-wan01`, `isp-core01` | `c8000v` 17.13.01a | 5 | 2 | 6 | 10 | 30 |
| `dc1-spine01/02`, `dc1-leaf01/02`, `dc1-acc01`, `br1-sw01`, `br2-sw01` | `veos` 4.35.6M | 7 | 2 | 4 | 14 | 28 |
| `br1-pc01`, `br2-pc01` | `win11` 25H2 | 2 | 2 | 6 | 4 | 12 |
| `dc1-srv01` | `ubuntu` 24.04 | 1 | 1 | 1 | 1 | 1 |
| `br1-host01`, `br2-host01` | `ubuntu` 24.04 (Alpine deferred, ADR 0034) | 2 | 1 | 1 | 2 | 2 |
| EVE-NG host OS, Docker, KSM | | | | | | ~6 |
| **Total** | | **21 nodes** | | | **47** (2:1 on 24 vCPU) | **111** |
| This repository's share | | | | | | 115 |
| design-lab's share (section 3b) | | | | | | 40 |
| Ceiling | | | | | | 155 |

Adding a node inside EVE-NG is a change to this table and to `topology/`;
the builder refuses a topology whose RAM sum exceeds this repository's share. The share is the old ceiling: the 40 GB
ADR 0094 added belong to design-lab, so a topology that grows into them is a decision, not an edit. VM 300's RAM minus
the ceiling stays **13 GB** (128 - 115 before, 168 - 155 now): design-lab reads EVE-NG's total from `/api/status` and
subtracts that gap (its `eve_reserved_gb`) to get the ceiling, so the gap and the ceiling move together.

### 3a. The scratch lab, on loan from the Palo Alto reservation (ADR 0084)

The skills eval suite's scratch lab (`topology/skills-lab.yaml`) runs only while `lab.firewalls` is false in
`topology/enterprise.yaml`. It borrows 18 GB of the 32 GB the four PA-VMs would use; turning the firewalls on means
deleting the scratch lab first (`make skills-lab-down`). `tests/test_skills_lab.py` refuses `firewalls: true` while
the scratch topology exists, and checks the sum below.

| Node | Image | Count | vCPU each | RAM each (GB) | vCPU total | RAM total (GB) |
|---|---|---|---|---|---|---|
| `skl-r1`, `skl-r2`, `skl-r3` (scratch) | `c8000v` 17.13.01a | 3 | 2 | 6 | 6 | 18 |

With the loan: enterprise nodes without the firewalls (73) + scratch (18) + EVE-NG host (~6) = **97 GB** of this
repository's 115 GB share; vCPU 31 + 6 = 37 on 24 (oversubscribed as above).

### 3b. design-lab's share (ADR 0094)

The separate design-lab project (ADR 0091) builds one disposable lab per design in `/design-lab/` with its own account
(ADR 0093). It sizes and checks its labs itself, live, before every deploy: running nodes in every other lab + the
EVE-NG host (6 GB) + its lab's RAM must fit the 155 GB ceiling, or it refuses (its spec 05, `BUDGET_EXCEEDED`). The
40 GB were sized from its plan, not measured here:

| design-lab lab | Nodes | RAM (GB) | With today's other labs running (73 + 18 + 6 = 97 GB) |
|---|---|---|---|
| Walking skeleton | 4 | 16 | 113 of 155 |
| Prototype-0 (C8000v at 4 GB, assumed; its V-03) | 7 C8000v + 2 vEOS | 36 | 133 of 155 |
| Prototype-0 at the 6 GB C8000v fallback | 7 C8000v + 2 vEOS | 50 | 147 of 155 |

With the firewall track on (`lab.firewalls: true`, the scratch lab deleted: 105 + 6 = 111 GB), a 36 GB design lab
needs 147 GB and still fits; the 50 GB fallback does not (161), so design-lab waits or the owner stops something with
that lab's own tooling. design-lab never stops another lab.

Disk: VM 300's disk grows 200 -> 350 GB so that at least 150 GB stay available for design-lab's node overlays (its
V-01). Discovery recorded 39 GB used on 2026-09-06; ADR 0094's Part A measured 150 GB used on 2026-12-01, which the
300 GB first planned would have left at about 130 GB available.

## 4. k3s workload budget (inside the three 4 vCPU / 12 GB nodes)

Requests are what the Helm values set; limits are 2x requests unless noted.
Sum of requests must stay under ~24 GB so that one node can fail (PID E5).

| Workload | Phase | RAM request (GB) | Note |
|---|---|---|---|
| Cilium + Hubble (3 nodes) | 3 | 1.5 | 0.5 per node |
| Longhorn (3 nodes) | 3 | 3.0 | 1 per node |
| kube-system, Traefik, MetalLB, cert-manager, kube-vip, CNPG operator | 3 | 2.5 | |
| CloudNativePG clusters x2 (Keycloak, Gitea; Zabbix's removed by ADR 0071) | 3/8/9 | 3 | 1.5 each, single instance |
| Keycloak | 9 | 1.5 | |
| tac_plus-ng | 9 | 0.1 | |
| kube-prometheus-stack (Prometheus 10-day retention, Alertmanager, Grafana, exporters) | 7 | 3.0 | |
| Loki (single binary) + Alloy (3 nodes + the syslog receiver) | 7 | 2.5 | |
| gNMIc | 7 | 0.3 | |
| Oxidized | 8 | 0.5 | |
| Vault (Raft, 1 replica) | 8 | 0.5 | |
| Gitea + Actions runner controller | 8 | 0.7 | |
| **Total requests** | | **19.1** | of 36 GB; survives one node loss with ~5 GB to spare (22.1 before ADR 0071 removed Zabbix) |

Longhorn volumes (2 replicas each): Prometheus 10 GB and Loki 10 GB as built in phase 7 (ADR 0051; the plan said 30 + 20), three
Postgres 10 GB each (Zabbix's 12 GB freed by ADR 0071), Gitea 10 GB, Vault 2 GB, Oxidized 2 GB, Garage backups
bucket 20 GB (+2 GB metadata) = 116 GB logical, 232 GB physical across the
150 GB of Longhorn disk on three nodes (over-provisioning 200 %, ADR 0031). **This does not fit at 2 replicas**; Phase 3 sets Prometheus and
Loki to 1 replica (they are rebuildable telemetry) which brings physical usage
to 128 GB. Recorded here so that Phase 3 does not discover it.

## 5. Levers, in the order they are pulled

1. **Give design-lab's 40 GB back: EVE-NG 168 -> 128 GB** (ADR 0094; requires stopping every EVE-NG lab and
   restarting VM 300, an approval-gated action). design-lab then fits only while other labs are stopped. Trimming
   further, to 120 GB, frees another 8 GB: this repository's labs plan 111 GB of their 115 GB share.
2. ~~**Panorama 24 -> 16 GB** (frees 8 GB) if it runs in Management Only mode
   without complaint; verified by `show system resources` in Phase 10.~~ Pulled with ADR 0053.
3. ~~**Containerlab 16 -> 12 GB** (frees 4 GB) if only five cEOS nodes are used.~~ No longer holds: the dev
   topology runs two C8000v at ~4 GB each in nested KVM (ADR 0063), with two vEOS at 4 GB, so 20 GB is its floor. What replaces it
   was operational: stop the dev topology or the dev stack while the firewall track needed the RAM. Moot since
   ADR 0089 deleted both VMs and gave back their 44 GB.
4. **k3s nodes 12 -> 10 GB** (frees 6 GB) only if section 4 requests stay under
   18 GB.

Levers are pulled in a PR that amends this file, never ad hoc.

## 6. Non-compute costs

| Item | Estimate | Basis |
|---|---|---|
| Electricity | ~216 kWh/month, ~$30/month | 300 W average draw, $0.14/kWh (owner to confirm the tariff) |
| Licences | $0 incremental | EVE-NG Pro owned to 2027-04-15; all images eval or free lab editions (manifest) |
| Cloud | $0 | ServiceNow PDI is free; no cloud resources |
| Claude Code tokens | Existing subscription | PID Domain 7 |
