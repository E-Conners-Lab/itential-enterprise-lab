# 0091 — design-lab has its own management range behind oob-gw

- **Status:** proposed (applied when the owner runs the steps below)
- **Date:** 2026-12-01
- **Related:** ADR 0003 (the 10.100.0.0/14 supernet and the block kept for future management networks), ADR 0004
  (oob-gw), ADR 0030 (the return path), ADR 0063 and ADR 0089 (the routed Containerlab /24, now released), ADR 0084 (the
  skills lab's MACs on pnet1)

## Context

`design-lab` is a separate project of the owner's (its own repository, `~/PycharmProjects/design-lab`): a design-first
study lab driven from Claude Code. For each network design it builds one disposable EVE-NG lab (`/design-lab/dsn-<id>.unl`,
devices `dsn-<id>-<node>`), validates it and tears it down. It never edits this repository: what it needs on the
platforms arrives as prerequisite PRs here (its spec 06, LR-1 to LR-6). This is LR-2.

Its nodes need management addresses on `pnet1`, the OOB layer 2, that the Mac can reach and that cannot collide with
production. The OOB /24 has about 32 unassigned addresses, mixed in with production's blocks; a lab of nine nodes, run
several at a time, would exhaust them and blur what is production. ADR 0003 keeps 10.100.4.0 - 10.100.255.255 for future
management networks; 10.100.1.0/24 stays for a second OOB VLAN, and 10.100.2/3 were released on 2026-12-01 (ADR 0089),
so a route or an ARP entry somewhere may still name them.

## Decision

1. **The range is `10.100.4.0/24`**, role `design-lab-mgmt`, in `topology/ipam.yaml` (`prefixes`, and `design_lab` for
   its gateway and allow list). `netbox-seed.yml` seeds it like every prefix. This repo owns the prefix and its gateway
   only: slots, node addresses and MACs inside it are design-lab's (its spec 05), and no address row here ever sits in
   it.
2. **Its gateway is `10.100.4.1`, a second address on oob-gw's OOB leg (`vmbr1`).** The play writes
   `/etc/netplan/62-design-lab-gateway.yaml`, reads netplan's merged view back with `netplan get` (which applies
   nothing) and requires both the OOB address and the new one in it; a file that does not merge is removed again. Only
   then does `ip addr add` make the address live. Never `netplan apply`: oob-gw is the lab's only gateway and an apply
   bounces both legs (the lesson of `docs/ip-plan.md` 3.3). The nodes are on the same layer 2, so no route is needed.
3. **Forward rules on oob-gw** (`oob-gw-nftables.conf.j2`): anything from the range to the rest of the lab supernet
   (10.100.0.0/14, production's OOB hosts included) is dropped, right after the established-flows rule and before the
   rules that forward lab traffic. The home LAN and the range reach each other through the rules the rest of the lab
   already uses (the workstation rule and lab -> internet, which also covers the range's internet egress). oob-gw
   answers on its own addresses through the input chain (DNS, NTP), so it stays reachable. `design_lab.oob_allow` names
   the production hosts the range may still open connections to, each rendered as an accept before the drop: empty
   now, `iag-01` when design-lab's governed path arrives (its MVP, LR-5), in that PR.
4. **Order (PLAN-07):** the ruleset is written, the handler flushed and the live forward chain read back for the drop;
   the boot file is proven; only then does the address go live. A run that cannot prove the drop stops before the
   address exists. `--tags design-lab` runs exactly these steps.

## Consequences

- design-lab's nodes reach the owner's Mac (and the Mac them) and the internet, and no production OOB host through
  oob-gw. The reverse direction is not restricted: a production host can still open a connection to a design-lab node,
  as it can to any lab address. Nothing in production does today.
- **What the drop is not (PLAN-09):** a routing-layer control. It binds every node that uses its gateway, which is how
  design-lab renders every node (mask /24, gateway .1). `pnet1` is one flat segment shared with production's OOB hosts,
  so a node configured by hand with an OOB address, or a wider mask, reaches them without crossing oob-gw. design-lab's
  own guard and its MAC and address sweeps are the controls for that, not this ruleset.
- The plan for the OOB /24 is unchanged; the reserved block shrinks to 10.100.5.0 - 10.100.255.255.
- oob-gw gains a second address on its OOB leg. dnsmasq serves DHCP only on the ranges it is given, so the range gets
  no DHCP; unbound and chrony already admit the whole supernet.

## Alternatives considered

- **Squeeze design-lab into the OOB /24 (`10.100.0.96 - .127`)**, no oob-gw change. About three small labs, mixed with
  production's blocks: rejected by design-lab's plan (P-2).
- **A separate layer 2 (a tagged VLAN on `vmbr1` and its own EVE-NG `pnet`)**: a real boundary against a node that
  misconfigures itself, but a VM 300 network change, an EVE-NG cloud and a VLAN interface on oob-gw, for a single-user
  study lab whose nodes are rendered by its own code. Kept as the step to take if design-lab ever runs untrusted
  configurations.
- **Reuse 10.100.2.0/24**, just released. A stale route or ARP entry could still name it; ADR 0089 keeps released
  prefixes out of use.

## Applying it (owner, from the Mac Mini that holds `.env`, NordVPN off)

```bash
set -a; . ./.env; set +a; export NETBOX_API=$NETBOX_URL
(cd ansible && ansible-playbook playbooks/oob-gw.yml --tags design-lab)
(cd ansible && ansible-playbook playbooks/netbox-seed.yml)
```

Checks: from the Mac, `ping -c 2 10.100.4.1` answers; on oob-gw, `sudo nft list chain inet filter forward` shows the
design-lab drop, `ip -4 -o addr show` both addresses on the OOB leg and `sudo netplan get ethernets` both under that leg;
`verify/test-02-oob.sh` S1.4 finds the prefix in NetBox. Nothing here touches EVE-NG or a running lab. Undo: delete the
netplan file, `ip addr del 10.100.4.1/24 dev <OOB leg>`, revert this change and re-run the play.
