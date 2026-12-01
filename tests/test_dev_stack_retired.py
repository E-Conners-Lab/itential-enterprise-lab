"""ADR 0088: the dev stack (`itential-dev`, VM 205, and `clab`, VM 230) is retired; production is the only Platform.

Retired, not deleted: both VMs are stopped with onboot=0 and their disks kept until the owner decides. These tests hold
the repo to that state - nothing builds, verifies, inventories or sends work to the dev stack, and its addresses are
held (`deprecated`), not released, while the disks still carry them. The dormant recipe (the dev overlay, the dev plays,
tofu/itential, tofu/clab, clab/) is still held by tests/test_dev_stack.py and tests/test_clab.py until the release PR.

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
    adr = next((ROOT / "docs" / "adr").glob("0088-*.md")).read_text()
    assert "**Supersedes:** ADR 0063" in adr
    old = next((ROOT / "docs" / "adr").glob("0063-*.md")).read_text()
    status = next(ln for ln in old.splitlines() if ln.startswith("- **Status:**"))
    assert "superseded by 0088" in status


def test_both_oracles_say_retired() -> None:
    assert VERSIONS["dev"]["retired"] == RETIRED
    assert CLAB["retired"] == RETIRED


def test_the_addresses_are_held_not_released() -> None:
    """The stopped disks still carry them: released, they could be handed out and collide with a restart. Released
    only by the PR that follows the owner's disk decision."""
    rows = {r["hostname"]: r for r in IPAM["addresses"]}
    for name, address in RETIRED_VMS.items():
        assert rows[name]["address"] == address
        assert rows[name]["status"] == "deprecated", f"{name} must be held as deprecated (ADR 0088)"
    prefixes = {p["prefix"]: p for p in IPAM["prefixes"]}
    for prefix, role in RETIRED_PREFIXES.items():
        assert prefixes[prefix]["role"] == role and prefixes[prefix]["status"] == "deprecated"


def test_deprecated_is_only_the_retired_dev_stack() -> None:
    """`deprecated` means "retired, held"; nothing else in the plan may carry it by accident."""
    held = {r["hostname"] for r in IPAM["addresses"] if r["status"] == "deprecated"}
    assert held == set(RETIRED_VMS)
    held_prefixes = {p["prefix"] for p in IPAM["prefixes"] if p["status"] == "deprecated"}
    assert held_prefixes == set(RETIRED_PREFIXES)


def test_netbox_keeps_the_vms_as_decommissioning_and_the_inventory_drops_them() -> None:
    play = yaml.safe_load((ROOT / "ansible" / "playbooks" / "netbox-vms.yml").read_text())[0]
    vms = {v["name"]: v for v in play["vars"]["vms"]}
    for name in RETIRED_VMS:
        assert vms[name].get("status") == "decommissioning", f"{name} stays in NetBox as decommissioning (ADR 0088)"
    others = [n for n, v in vms.items() if n not in RETIRED_VMS and "status" in v]
    assert not others, f"only the retired VMs carry a status: {others}"
    task = next(t for t in play["tasks"] if t["name"] == "Virtual machines")
    assert task["netbox.netbox.netbox_virtual_machine"]["data"]["status"] == "{{ item.status | default('active') }}"
    inventory = yaml.safe_load((ROOT / "ansible" / "inventory" / "netbox.yml").read_text())
    assert inventory["vm_query_filters"] == [{"status": "active"}], "the inventory must return active VMs only"


@pytest.mark.parametrize("module", ["itential/itential.tf", "clab/clab.tf"])
def test_tofu_declares_the_vms_stopped(module: str) -> None:
    """As the owner left them: a plan shows no drift and an apply cannot start them again."""
    tf = (ROOT / "tofu" / module).read_text()
    assert re.search(r"^\s*on_boot\s*=\s*false\s*$", tf, re.M), f"{module}: on_boot must be false"
    assert re.search(r"^\s*started\s*=\s*false\s*$", tf, re.M), f"{module}: started must be false"
    assert len(re.findall(r"^\s*(on_boot|started)\s*=", tf, re.M)) == 2, f"{module}: one on_boot and one started"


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
    assert "ADR 0088" in recipe and recipe.rstrip().endswith("exit 1")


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
