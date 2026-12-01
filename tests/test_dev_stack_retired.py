"""ADR 0089: the dev stack (`itential-dev`, VM 205, and `clab`, VM 230) is retired; production is the only Platform.

Both VMs were stopped on 2026-11-30 and deleted on 2026-12-01 with the owner's approval. These tests hold the repo to
that: nothing builds, verifies, inventories or sends work to the dev stack, its addresses and prefixes are released
(the seed deletes them from NetBox, oob-gw drops its route), and tofu/itential and tofu/clab are gone, so no plan or
apply can re-create a VM. The dormant recipe (the dev overlay, the dev plays, clab/) is still held by
tests/test_dev_stack.py and tests/test_clab.py until a later PR removes it.

They run in CI with no lab access.
"""

from __future__ import annotations

import ipaddress
import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
RETIRED = "2026-11-30"
DELETED = "2026-12-01"
VERSIONS = yaml.safe_load((ROOT / "itential" / "versions.yaml").read_text())
CLAB = yaml.safe_load((ROOT / "clab" / "versions.yaml").read_text())
IPAM = yaml.safe_load((ROOT / "topology" / "ipam.yaml").read_text())
MAKEFILE = (ROOT / "Makefile").read_text()

RETIRED_VMS = {"itential-dev": "10.100.0.65", "clab": "10.100.0.224"}
RETIRED_PREFIXES = {"10.100.2.0/24": "clab-management", "10.100.3.0/24": "clab-inband"}
# every Make target that builds, starts or configures the dev stack (ADR 0063); each must refuse first
DEV_TARGETS = ("phase-itential", "phase-flowai", "dev-stack", "clab-dev", "netbox-token-dev", "vault-dev")


def _prerequisites(target: str) -> list[str]:
    m = re.search(rf"^{re.escape(target)}:([^#\n]*)", MAKEFILE, re.M)
    assert m, f"no Make target {target}"
    return m.group(1).split()


def test_the_adr_supersedes_0063() -> None:
    adr = next((ROOT / "docs" / "adr").glob("0089-*.md")).read_text()
    assert "**Supersedes:** ADR 0063" in adr
    old = next((ROOT / "docs" / "adr").glob("0063-*.md")).read_text()
    status = next(ln for ln in old.splitlines() if ln.startswith("- **Status:**"))
    assert "superseded by 0089" in status


def test_both_oracles_say_retired_and_deleted() -> None:
    assert VERSIONS["dev"]["retired"] == RETIRED and VERSIONS["dev"]["deleted"] == DELETED
    assert CLAB["retired"] == RETIRED and CLAB["deleted"] == DELETED


def test_the_addresses_and_prefixes_are_released() -> None:
    """The convention for a released address: the row goes, so netbox-seed.yml deletes the reservation and oob-gw's
    unbound stops answering for its names. Prefixes are listed in released_prefixes, which the seed deletes."""
    rows = IPAM["addresses"]
    assert not {r["address"] for r in rows} & set(RETIRED_VMS.values()), "a deleted VM's address is still allocated"
    names = {n for r in rows for n in (r["hostname"], *r.get("aliases", []))}
    assert not names & {"itential-dev", "mcp-dev", "clab"}, "a deleted VM's name still resolves"
    assert {p["prefix"] for p in IPAM["released_prefixes"]} == set(RETIRED_PREFIXES)
    assert not {p["prefix"] for p in IPAM["prefixes"]} & set(RETIRED_PREFIXES)


def test_the_seed_deletes_the_released_prefixes() -> None:
    play = yaml.safe_load((ROOT / "ansible" / "playbooks" / "netbox-seed.yml").read_text())[0]
    task = next(t for t in play["tasks"] if t["name"] == "Released prefixes deleted")
    module = task["netbox.netbox.netbox_prefix"]
    assert module["state"] == "absent" and module["data"] == {"prefix": "{{ item.prefix }}"}
    assert task["loop"] == "{{ released_prefixes | default([]) }}", "deletes only what ipam.yaml lists by name"


def test_netbox_drops_the_deleted_vms() -> None:
    play = yaml.safe_load((ROOT / "ansible" / "playbooks" / "netbox-vms.yml").read_text())[0]
    names = {v["name"] for v in play["vars"]["vms"]}
    assert not names & set(RETIRED_VMS), "a deleted VM is still registered"
    assert any(t["name"] == "Retired virtual machines deleted" for t in play["tasks"]), "the prune removes them"
    task = next(t for t in play["tasks"] if t["name"] == "Virtual machines")
    assert task["netbox.netbox.netbox_virtual_machine"]["data"]["status"] == "active"


def test_oob_gw_removes_the_route_and_never_applies_netplan() -> None:
    """The route to the clab mgmt /24 (via the deleted .224) goes: the boot file is removed and each released prefix
    the kernel still routes is deleted. Never `netplan apply` on the lab's only gateway: the return-path file's apply
    stays the play's only one."""
    play = yaml.safe_load((ROOT / "ansible" / "playbooks" / "oob-gw.yml").read_text())[0]
    routes = [t for t in play["tasks"] if "routes" in (t.get("tags") or [])]
    assert len(routes) == 1, "oob-gw.yml needs exactly one routes-tagged task"
    text = yaml.safe_dump(routes[0])
    assert "clab/versions.yaml" not in text and "ip route replace" not in text
    block = routes[0]["block"]
    gone = next(t for t in block if "ansible.builtin.file" in t)["ansible.builtin.file"]
    assert gone == {"path": "/etc/netplan/61-lab-routes.yaml", "state": "absent"}
    show = next(t for t in block if "ip route show" in str(t.get("ansible.builtin.command", "")))
    assert show["loop"] == "{{ released_prefixes }}" and show["changed_when"] is False
    delete = next(t for t in block if "ip route del" in str(t.get("ansible.builtin.command", "")))
    assert delete["ansible.builtin.command"] == "ip route del {{ item.item.prefix }}"
    assert delete["when"] == "item.stdout | trim | length > 0" and delete["changed_when"] is True
    assert "netplan apply" not in text
    applies = [t for t in play["tasks"] if "netplan apply" in yaml.safe_dump(t)]
    assert len(applies) == 1 and applies[0]["when"] == "return_path is changed"


def test_no_tofu_module_can_recreate_a_deleted_vm() -> None:
    """Their state lived on the workstation (ADR 0029); with the VMs gone a plan there wanted to re-create them."""
    for module in ("itential", "clab"):
        assert not (ROOT / "tofu" / module).exists(), f"tofu/{module} must go with its VM"
        assert f"tofu/{module}" not in "\n".join(
            ln for ln in MAKEFILE.splitlines() if ln.startswith("\t") and not ln.lstrip("\t@").startswith("#")
        ), f"a Makefile recipe still runs tofu in tofu/{module}"
    for target in ("plan-itential", "plan-clab"):
        assert not re.search(rf"^{target}:", MAKEFILE, re.M)


def test_make_up_no_longer_builds_the_dev_stack() -> None:
    phases = re.search(r"^PHASES := (.*)$", MAKEFILE, re.M).group(1).split()
    assert "itential" not in phases and "flowai" not in phases, "make up would build the retired dev stack"
    reachable, todo = set(), [f"phase-{p}" for p in phases]
    while todo:
        target = todo.pop()
        if target in reachable or not re.search(rf"^{re.escape(target)}:", MAKEFILE, re.M):
            continue
        reachable.add(target)
        todo.extend(_prerequisites(target))
    assert not reachable & set(DEV_TARGETS), f"make up reaches {sorted(reachable & set(DEV_TARGETS))}"


@pytest.mark.parametrize("target", DEV_TARGETS)
def test_every_dev_target_refuses_before_it_does_anything(target: str) -> None:
    assert _prerequisites(target)[:1] == ["dev-retired"], f"{target} must list dev-retired first"


def test_dev_retired_fails_loud_and_names_the_adr() -> None:
    recipe = re.search(r"^dev-retired:\n((?:\t[^\n]*\n)+)", MAKEFILE, re.M).group(1)
    assert "ADR 0089" in recipe and recipe.rstrip().endswith("exit 1")


def test_no_dev_verify_is_left() -> None:
    """verify-dev and the dev tier's scripts went with the stack; run.sh's exclusion rule stays, with nothing to skip."""
    assert not re.search(r"^verify-dev:", MAKEFILE, re.M)
    dev = [p.name for p in (ROOT / "verify").glob("test-*.sh") if re.search(r"-dev(-|\.sh$)", p.name.removeprefix("test-"))]
    assert not dev, f"dev-tier verifies still present: {dev}"
    assert not (ROOT / "scripts" / "twin-key-to-vault.py").exists()


def _in_retired_prefix(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    return any(ip in ipaddress.ip_network(p) for p in RETIRED_PREFIXES) or address in RETIRED_VMS.values()


def test_no_router_target_sits_on_the_retired_topology() -> None:
    """clab-rtr1 left aws_vpn.targets (closed since ADR 0070) and revert_push.targets: production's Push Configuration
    with Revert Timer no longer offers it, and config-push-revert no longer binds its password."""
    for table in (VERSIONS["aws_vpn"]["targets"], VERSIONS["revert_push"]["targets"]):
        assert "clab-rtr1" not in table
        for name, entry in table.items():
            mgmt = (entry.get("target") or entry).get("mgmt_host")
            assert mgmt and not _in_retired_prefix(mgmt), f"{name} is managed on the retired topology ({mgmt})"
    service = next(s for s in VERSIONS["terraform_run"]["edge_services"] if s["name"] == "config-push-revert")
    assert not any("CLAB" in s["target"] for s in service["secrets"])


def test_no_built_workflow_names_the_retired_router() -> None:
    for path in sorted((ROOT / "itential" / "workflows").glob("*.json")):
        text = path.read_text()
        json.loads(text)
        assert "clab-rtr1" not in text and "10.100.2.11" not in text, f"{path.name} still carries clab-rtr1"


def test_production_reads_nothing_from_the_dev_stack() -> None:
    """The production oracle never named the sandbox; it must not start to."""
    ha2 = (ROOT / "itential" / "ha2" / "versions.yaml").read_text()
    for needle in ("itential-dev", "mcp-dev", "10.100.0.65", "10.100.0.224", "10.100.2.", "10.100.3."):
        assert needle not in ha2, f"itential/ha2/versions.yaml names {needle}"
