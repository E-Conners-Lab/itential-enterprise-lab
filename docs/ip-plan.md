# IP plan

Phase 1 deliverable. NetBox is the source of truth for every address below
(ADR 0002); this file is the human-readable intent that Phase 2 seeds into
NetBox. Nothing here is configured on any device yet.

## 1. What must not collide

| Prefix | Owner | Why it is off limits |
|---|---|---|
| 192.168.68.0/22 | Home LAN (`vmbr0`) | Proxmox host .161, NetBox .110, EVE-NG .240 live here. Never touched by this repo |
| 172.29.129.0/24 | EVE-NG `nat0` | EVE built-in NAT cloud (host .254, DHCP .1-.253). The one lab address in it is `dc1-wan01` Gi7 .250, VRF `INET`, the internet port (ADR 0068) |
| 172.29.130.0/24 | EVE-NG `wg0` | EVE Pro WireGuard |
| 172.17.0.0/16, 172.18.0.0/16 | Docker default bridges (EVE-NG, NetBox VM) | `docker0` and the first compose network |
| 172.20.20.0/24 | Containerlab default management network | Not used by the lab's topologies: the retired dev topology's mgmt network was 10.100.2.0/24, routed (section 3.3, ADR 0063, 0089). Kept here so nothing else ever takes the default |
| 10.42.0.0/16, 10.43.0.0/16 | k3s pod and service CIDRs (k3s defaults) | Kept at default; Cilium runs in tunnel mode so they never appear on the wire |

Everything this lab allocates lives inside **10.100.0.0/14** (10.100.0.0 -
10.103.255.255), which overlaps none of the above. Decision: ADR 0003.

## 2. Lab supernet layout

| Prefix | Role | Status |
|---|---|---|
| 10.100.0.0/24 | **OOB management** (`vmbr1` untagged, EVE-NG `pnet1`) | Allocated in Phase 1, seeded into NetBox in Phase 2 |
| 10.100.1.0/24 | Reserved for a second OOB VLAN if the flat /24 ever fills (ADR 0003) | Reserved |
| 10.100.2.0/24 | *(released)* was the dev topology's Containerlab management, routed via `clab` (section 3.3, ADR 0063) | Released 2026-12-01 with the dev stack (ADR 0089) |
| 10.100.3.0/24 | *(released)* was the dev topology's Containerlab in-band, host-internal to `clab` (ADR 0063) | Released 2026-12-01 with the dev stack (ADR 0089) |
| 10.100.4.0/24 | **design-lab management** (EVE-NG `pnet1`, gateway `10.100.4.1` on `oob-gw`): the disposable labs of the separate design-lab project (section 3.4, ADR 0091) | Allocated 2026-12-01 |
| 10.100.5.0/24 - 10.100.255.0/24 | Reserved for future management / service networks | Reserved |
| 10.101.0.0/16 | Data-centre in-band (spine/leaf underlay, server VLANs, firewall transit) | Detailed in the network-topology phase |
| 10.102.0.0/16 | Branch in-band (one /20 per branch) | Detailed in the network-topology phase |
| 10.103.0.0/16 | WAN / transit (simulated ISP, tunnels, loopbacks) | Detailed in the network-topology phase |

The in-band /16s are reserved now so that nothing else grabs them; their
sub-allocation is a topology decision and belongs to the phase that builds the
EVE-NG lab.

## 3. OOB management network: 10.100.0.0/24

- **Where it lives:** Proxmox `vmbr1` (VLAN-aware, untagged / PVID 1) and EVE-NG
  `pnet1` (via a second vNIC on VM 300, discovery assumption 6). No cable on
  `nic2` is required (assumption 2).
- **Gateway:** `10.100.0.1` on a dedicated `oob-gw` VM that also has a leg on
  `vmbr0`. It NATs OOB traffic to the home LAN / internet and is the only path
  between the two. The Proxmox host itself gets **no** IP on `vmbr1`. Decision:
  ADR 0004.
- **Workstation access:** a static host route for 10.100.0.0/14 via the
  `oob-gw` home-LAN address (the Mac only; nothing is changed on the home
  router).
- **DHCP:** only the pool in `.240-.254`, served by the DDI service, for
  first-boot / ZTP. Every named host has a static reservation in NetBox.

### 3.1 Allocation blocks

| Range | Block | Rule |
|---|---|---|
| .0 | network | |
| .1 - .15 | Infrastructure | gateway, hypervisor-adjacent things |
| .16 - .31 | k3s nodes and API VIP | |
| .32 - .63 | MetalLB LoadBalancer pool (32 VIPs) | one VIP per exposed k3s service |
| .64 - .95 | Service VMs on Proxmox | |
| .96 - .127 | Reserved (future service VMs) | |
| .128 - .143 | Network devices: firewalls (PA-VM) | EVE-NG nodes, `mgmt` interface |
| .144 - .159 | Network devices: WAN edge routers (C8000v) | |
| .160 - .191 | Network devices: switches (vEOS) | |
| .192 - .223 | Lab endpoints (Windows / Linux) | |
| .224 - .239 | Containerlab CI host and reserved | |
| .240 - .254 | DHCP pool (first boot / ZTP) | |
| .255 | broadcast | |

### 3.2 Static assignments (seeded into NetBox in Phase 2)

Hostnames are the left-hand label in the lab DNS zone (section 4). Placement
"Proxmox" means a VM managed by OpenTofu; "EVE-NG" means a node in the lab
topology; "k3s VIP" means a MetalLB address.

| IP | Hostname | Placement | Service / phase |
|---|---|---|---|
| 10.100.0.1 | oob-gw | Proxmox | OOB gateway + NAT (phase 2) |
| 10.100.0.2 | eve | EVE-NG `pnet1` | EVE-NG management on OOB (phase 2) |
| 10.100.0.3 | *(reserved)* | | Proxmox host, only if a host IP on `vmbr1` is ever approved |
| 10.100.0.4 - .15 | *(reserved)* | | |
| 10.100.0.16 | k3s-01 | Proxmox | k3s server (phase 3) |
| 10.100.0.17 | k3s-02 | Proxmox | k3s server (phase 3) |
| 10.100.0.18 | k3s-03 | Proxmox | k3s server (phase 3) |
| 10.100.0.19 | k3s-api | VIP (kube-vip) | Kubernetes API (phase 3) |
| 10.100.0.20 - .31 | *(reserved)* | | future k3s workers |
| 10.100.0.32 | ingress | k3s VIP | cluster ingress controller (phase 3) |
| 10.100.0.33 | keycloak | k3s VIP | identity (phase 10) |
| 10.100.0.34 | tacacs | k3s VIP | tac_plus (phase 10) |
| 10.100.0.35 | *(released)* | | was `zabbix` until ADR 0071 removed Zabbix (2026-10-04) |
| 10.100.0.36 | grafana | k3s VIP | Grafana (phase 7) |
| 10.100.0.37 | prometheus | k3s VIP | Prometheus, alias `alertmanager` (phase 7, ADR 0051) |
| 10.100.0.38 | loki | k3s VIP | Loki API + Alloy syslog receiver (phase 7) |
| 10.100.0.39 | gnmic | k3s VIP | gNMIc metrics (phase 7) |
| 10.100.0.40 | oxidized | k3s VIP | Oxidized (phase 9) |
| 10.100.0.41 | vault | k3s VIP | Vault (phase 9) |
| 10.100.0.42 | gitea | k3s VIP | Gitea HTTP + SSH (phase 9) |
| 10.100.0.43 | knowledge | k3s VIP | netops-knowledge MCP server, admits iag-01 only (phase 15, ADR 0074) |
| 10.100.0.44 - .63 | *(pool)* | k3s VIP | unassigned MetalLB pool |
| 10.100.0.64 | netbox | Proxmox (VM 110, second NIC) | NetBox OOB leg (phase 2) |
| 10.100.0.65 | *(released)* | | was `itential-dev` (alias `mcp-dev`), the Copilot dev stack (ADR 0063), until VM 205 was deleted with it (ADR 0089, 2026-12-01). Released once before at S11.8 (ADR 0053) |
| 10.100.0.66 | *(reserved)* | | released 2026-09-07: the separate `iag` VM was dropped with the container path |
| 10.100.0.67 | nios | Proxmox | Infoblox NIOS grid master, LAN1 (phase 13, firewall track) |
| 10.100.0.68 | ddi-fallback | Proxmox | BIND9 + Kea (phase 11) |
| 10.100.0.70 | panorama | Proxmox | Panorama (phase 13, firewall track) |
| 10.100.0.71 | iap-lb | Proxmox | nginx load balancer for the Platform nodes; carries `itential.lab.internal` since the S11 cut-over (phase 8, ADR 0053) |
| 10.100.0.72 | iap-01 | Proxmox | Platform node 1 (phase 8, ADR 0053) |
| 10.100.0.73 | iap-02 | Proxmox | Platform node 2 (phase 8, ADR 0053) |
| 10.100.0.74 | mongo-01 | Proxmox | MongoDB replica set rs0 (phase 8, ADR 0053) |
| 10.100.0.75 | mongo-02 | Proxmox | MongoDB replica set rs0 (phase 8, ADR 0053) |
| 10.100.0.76 | mongo-03 | Proxmox | MongoDB replica set rs0 (phase 8, ADR 0053) |
| 10.100.0.77 | redis-01 | Proxmox | Redis + Sentinel (phase 8, ADR 0053) |
| 10.100.0.78 | redis-02 | Proxmox | Redis + Sentinel (phase 8, ADR 0053) |
| 10.100.0.79 | redis-03 | Proxmox | Redis + Sentinel (phase 8, ADR 0053) |
| 10.100.0.80 | iag-01 | Proxmox | Gateway 5 cluster (gateway5, etcd, runner) (phase 8, ADR 0053) |
| 10.100.0.81 | tools-01 | Proxmox | MCP server and Ollama, and the interim OpenLDAP (ADR 0055); aliases `mcp.lab.internal` and `ollama.lab.internal` (phase 8, ADR 0053) |
| 10.100.0.82 - .95 | *(reserved)* | | |
| 10.100.0.128 | dc1-fw01 | EVE-NG | PA-VM, DC HA pair member A |
| 10.100.0.129 | dc1-fw02 | EVE-NG | PA-VM, DC HA pair member B |
| 10.100.0.130 | br1-fw01 | EVE-NG | PA-VM, branch 1 |
| 10.100.0.131 | br2-fw01 | EVE-NG | PA-VM, branch 2 |
| 10.100.0.144 | dc1-wan01 | EVE-NG | C8000v DC WAN edge A |
| 10.100.0.145 | dc1-wan02 | EVE-NG | C8000v DC WAN edge B |
| 10.100.0.146 | br1-wan01 | EVE-NG | C8000v branch 1 WAN edge |
| 10.100.0.147 | br2-wan01 | EVE-NG | C8000v branch 2 WAN edge |
| 10.100.0.148 | isp-core01 | EVE-NG | C8000v simulated provider core |
| 10.100.0.152 | skl-r1 | EVE-NG | C8000v scratch router for skill evals (ADR 0084) |
| 10.100.0.153 | skl-r2 | EVE-NG | C8000v scratch router for skill evals (ADR 0084) |
| 10.100.0.154 | skl-r3 | EVE-NG | C8000v scratch router for skill evals (ADR 0084) |
| 10.100.0.160 | dc1-spine01 | EVE-NG | vEOS spine |
| 10.100.0.161 | dc1-spine02 | EVE-NG | vEOS spine |
| 10.100.0.162 | dc1-leaf01 | EVE-NG | vEOS leaf |
| 10.100.0.163 | dc1-leaf02 | EVE-NG | vEOS leaf |
| 10.100.0.164 | dc1-acc01 | EVE-NG | vEOS access / campus |
| 10.100.0.165 | br1-sw01 | EVE-NG | vEOS branch 1 switch |
| 10.100.0.166 | br2-sw01 | EVE-NG | vEOS branch 2 switch |
| 10.100.0.192 | dc1-srv01 | EVE-NG | Ubuntu server endpoint (DC) |
| 10.100.0.193 | br1-pc01 | EVE-NG | Windows 11 client (branch 1) |
| 10.100.0.194 | br2-pc01 | EVE-NG | Windows 11 client (branch 2) |
| 10.100.0.195 | br1-host01 | EVE-NG | Alpine/Ubuntu endpoint (branch 1) |
| 10.100.0.196 | br2-host01 | EVE-NG | Alpine/Ubuntu endpoint (branch 2) |
| 10.100.0.224 | *(released)* | | was `clab`, the Containerlab host for the dev topology (ADR 0063), until VM 230 was deleted with it (ADR 0089, 2026-12-01). Phase 12's CI twin must choose a new host |
| 10.100.0.240 - .254 | *(DHCP pool)* | DDI | first-boot / ZTP |

Phase numbers follow the order of amendment 1.18 (ADR 0050, 0053); `dc01` (10.100.0.69) and `iag` (10.100.0.66) were released and are deleted from NetBox by the seed play (ADR 0051). 10.100.0.65 was released at S11.8 and reassigned to `itential-dev` by ADR 0063. ADR 0089 retired `itential-dev` and `clab` (deleted 2026-12-01): 10.100.0.65, 10.100.0.224 and the two Containerlab prefixes are released, and the seed play deletes them from NetBox.

The EVE-NG node list is the *minimum* topology the PID commits to; the
network-topology phase may add nodes inside the blocks above without changing
this plan.

### 3.3 The routed Containerlab management prefix: 10.100.2.0/24 (ADR 0063; retired by ADR 0089)

> **Released 2026-12-01 (ADR 0089).** `clab` and `itential-dev` were deleted with the dev stack. Both prefixes are
> released (`topology/ipam.yaml` `released_prefixes`): `netbox-seed.yml` deletes them from NetBox and `oob-gw.yml`
> removes its route. The rest of this section records the design as it ran.

The dev topology's nodes (two C8000v, two vEOS-lab, all vrnetlab) sit on a Docker network on `clab` whose gateway is the
host itself (10.100.2.1). The prefix is routed, not NATed, so the Mac and `itential-dev` reach every node
on its own address:

- **`oob-gw`:** a static route `10.100.2.0/24 via 10.100.0.224`, persisted in a netplan file and applied
  with `ip route replace`, never `netplan apply` (on the lab's only gateway that drops every flow).
- **`itential-dev`:** the same static route, on-link, so dev-stack to device traffic never hairpins
  through `oob-gw`.
- **Return path (ADR 0030):** a node replies to its gateway on `clab`, which forwards to its default route
  `oob-gw`; `oob-gw` matches the flow in conntrack and hands the reply to the home router by the same
  policy route every lab reply uses. Mac-to-node and `itential-dev`-to-node are symmetric; another OOB
  host reaching a node hairpins through `oob-gw` one way and is not a requirement.
- **Who may reach it:** a DOCKER-USER allowlist on `clab` admits only `itential-dev` (10.100.0.65), the
  `clab` host itself and the home LAN; every other OOB host, production included, is dropped.
- **Not in NetBox:** the prefix and the two VMs are, the nodes are not. Every production consumer reads
  `status=active` devices with no site filter, so registering them would pull them into production's
  inventory and monitoring. The dev inventory reads `clab/versions.yaml` instead.

10.100.2.0/24 and not 10.100.1.0/24, because ADR 0003 keeps the latter for a second OOB VLAN; it is inside
the reserved range, outside every prefix in section 1 and away from the in-band /16s. 10.100.3.0/24 holds
the topology's point-to-point links, loopbacks and VLANs and never leaves the host.

**The AWS end's twin (itential-enterprise-lab step 6).** clab-rtr1's front door and the twin use two ranges that live
only inside the clab VM, on point-to-point container links, never routed anywhere: 198.51.100.0/24 (TEST-NET-2, the
twin's "internet": clab-rtr1 Gi4 .2, the NAT's "EIP" .20) and 10.0.1.0/24 (inside the pinned AWS VPC range
10.0.0.0/16, the twin's "VPC": the NAT .1, the twin .10). See `clab/README.md`.

### 3.4 The design-lab management range: 10.100.4.0/24 (ADR 0091)

The separate `design-lab` project builds one disposable EVE-NG lab per network design (`dsn-` names, management in VRF
`MGMT`). Its nodes' management interfaces sit on `pnet1`, the same layer 2 as the OOB /24, but take their addresses from
their own /24 so they never compete with the plan in section 3.2:

- **Gateway:** `10.100.4.1`, a second address on `oob-gw`'s OOB leg (`vmbr1`), made live with `ip addr add` and
  persisted in `/etc/netplan/62-design-lab-gateway.yaml`, which is checked with `netplan get` and never applied
  (`netplan apply` on the lab's only gateway drops every flow, section 3.3).
- **Who may reach whom (`oob-gw` forward chain):** the home LAN and the range reach each other (the workstation route
  10.100.0.0/14 already covers it), and the range reaches the internet through the same NAT as the rest of the lab.
  Anything from the range to the rest of the lab supernet is dropped, production's OOB hosts included; `oob-gw` itself
  answers on its own addresses (DNS, NTP). `topology/ipam.yaml` `design_lab.oob_allow` lists the production hosts the
  range may still open connections to: empty now, `iag-01` when design-lab's governed path arrives.
- **What the drop is not:** it binds nodes that use their gateway, which is how design-lab renders every node (mask /24,
  gateway .1). `pnet1` is one flat segment, so a node configured by hand with an OOB address reaches production hosts
  without crossing `oob-gw`. A separate layer 2 would close that and was not chosen (ADR 0091).
- **Not in this plan:** design-lab owns the slots, node addresses and MACs inside the /24. NetBox holds the prefix
  (`netbox-seed.yml`, role `design-lab-mgmt`); design-lab's own NetBox projection (its MVP) adds anything else.

## 4. Lab DNS

| Item | Value | Why |
|---|---|---|
| Lab zone | `lab.internal` | `.internal` is reserved by ICANN (2024) for exactly this use. `.local` (which EVE-NG uses by default) is mDNS and breaks resolvers; a public domain would need real registration for no gain. Decision: ADR 0005 |
| Service records | `<hostname>.lab.internal` | every row in 3.2 gets an A record and a PTR |
| Active Directory forest | `ad.lab.internal`, NetBIOS `LAB` | AD-integrated DNS, delegated from the lab zone. Keeps AD's DNS-owning behaviour out of the main zone |
| Reverse zone | `0.100.10.in-addr.arpa` | |
| Authoritative | Infoblox NIOS (primary), BIND9 on `ddi-fallback` (secondary via AXFR) | Infoblox eval expiry cannot take DNS down (PID pre-mortem) |
| Resolver for every VM / node | `10.100.0.67`, `10.100.0.68` in that order | |
| Home-LAN name for the gateway | none | the home router's DNS is not touched |
| Client resolver for `lab.internal` | 192.168.68.120 (`oob-gw` LAN leg) | macOS: `/etc/resolver/lab.internal`; Windows: NRPT rule or a conditional forwarder on the router if it supports one |

## 5. Open items for Phase 2

- `oob-gw` home-LAN address: **192.168.68.120** (resolved 2026-09-06, PID A-19).
  The router's DHCP pool is 192.168.68.131-192.168.71.250; the Proxmox host
  (.161) and EVE-NG (.240) sit inside it and would benefit from router
  reservations, which is outside this repo's scope.
- The home router carries a static route 10.100.0.0/14 via 192.168.68.120
  (owner-configured 2026-09-06, manual step 1b). A workstation running a VPN
  client that claims 10.0.0.0/8 (NordVPN on the Mac Mini does) needs the
  more-specific route from `scripts/workstation-route.sh` as well.
- A VLAN ID for OOB is deliberately **not** used (untagged on `vmbr1`); if the
  topology phase needs tagged lab VLANs on `vmbr1`, they come from 10.101 -
  10.103 and never from the OOB /24.

## 6. In-band allocation (Phase 4, ADR 0034)

**Generated** from `topology/enterprise.yaml` by `topology/derive.py --section6`; `tests/test_ipam.py` fails if this file and the topology disagree. Seeded into NetBox by `ansible/playbooks/netbox-topology.yml` and enriched by `netbox-enrich.yml` (ADR 0048).

| Prefix | Site | Role | Purpose |
|---|---|---|---|
| `10.0.0.0/16` | AWS us-east-1 | cloud | AWS VPC (pinned range) |
| `10.0.64.0/20` | AWS us-east-1 | cloud | AWS VPC private subnet |
| `10.0.80.0/20` | AWS us-east-1 | cloud | AWS VPC private subnet |
| `169.254.10.0/30` | WAN | wan-transit | Tunnel10 inner /30: dc1-wan01 .1, AWS .2 |
| `10.103.0.0/24` | WAN | wan-transit | ISP-to-site /30s |
| `10.103.100.0/24` | WAN | wan-transit | GRE/IPsec tunnels |
| `10.103.255.0/24` | WAN | wan-transit | router loopbacks |
| `10.101.255.0/24` | DC1 | dc-inband | fabric underlay /31s |
| `10.101.254.0/24` | DC1 | dc-inband | fabric loopbacks |
| `10.101.253.0/24` | DC1 | dc-inband | VTEP loopbacks |
| `10.101.252.0/30` | DC1 | dc-inband | MLAG peer link |
| `10.101.2.0/24` | DC1 | dc-inband | WAN edge to firewall routed /30s |
| `10.101.3.0/24` | DC1 | dc-inband | firewall bypass /30s (lab.firewalls false) |
| `10.101.1.0/24` | DC1 | dc-inband | VLAN 100 transit, VRF PROD (VLAN 100, VRF `PROD`) |
| `10.101.10.0/24` | DC1 | dc-inband | server VLAN 10 (VLAN 10, VRF `PROD`) |
| `10.102.16.0/20` | Branch 1 | branch-inband | branch 1 |
| `10.102.17.0/24` | Branch 1 | branch-inband | branch 1 users VLAN 10 (VLAN 10) |
| `10.102.32.0/20` | Branch 2 | branch-inband | branch 2 |
| `10.102.33.0/24` | Branch 2 | branch-inband | branch 2 users VLAN 10 (VLAN 10) |
| `172.29.129.0/24` | DC1 | internet | EVE-NG NAT cloud nat0, the internet ports (VRF `INET`) |

**Autonomous systems:** isp 65000, dc1 edge 65100, dc1 spine 65101, dc1 leaf 65102, dc1 fw 65103, br1 65201, br2 65202.

| VRF | Detail | Platforms |
|---|---|---|
| `MGMT` | OOB management (pnet1) | c8000v, veos |
| `WAN` | front-door VRF: provider transport only, RD `<asn>:1` | c8000v |
| `INET` | front-door VRF: internet through the EVE-NG NAT cloud | c8000v |
| `PROD` | DC1 tenant VRF (L3VNI 50001), RD `<router-id>:50001`, L3VNI 50001, RT `50001:50001` | veos |
