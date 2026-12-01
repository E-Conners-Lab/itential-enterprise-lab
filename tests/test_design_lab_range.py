"""ADR 0091: design-lab's management range, 10.100.4.0/24 on pnet1, with its gateway on oob-gw.

design-lab (a separate project) builds disposable EVE-NG labs whose management interfaces sit on the OOB layer 2. This
repo owns the prefix and the gateway only. tests/test_ipam.py holds the prefix to the plan (the block ADR 0003 reserves,
no released or kept-back /24, nothing of this plan inside it, oob_allow); these tests hold oob-gw: it makes the gateway
live without `netplan apply` and proves the boot file first, and its forward chain drops the range's traffic to the
rest of the lab before anything else could forward it, admitting only the hosts `design_lab.oob_allow` names.
"""

from __future__ import annotations

import ipaddress
import re
from pathlib import Path

import jinja2
import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
IPAM = yaml.safe_load((ROOT / "topology" / "ipam.yaml").read_text())
PHASE2 = yaml.safe_load((ROOT / "ansible" / "inventory" / "phase2.yml").read_text())["all"]["vars"]
PLAY = yaml.safe_load((ROOT / "ansible" / "playbooks" / "oob-gw.yml").read_text())[0]
NFT = ROOT / "ansible" / "playbooks" / "templates" / "oob-gw-nftables.conf.j2"
IP_PLAN = (ROOT / "docs" / "ip-plan.md").read_text()

RANGE = ipaddress.ip_network("10.100.4.0/24")
SUPERNET = ipaddress.ip_network(IPAM["supernet"])


def _render(oob_allow: list[str]) -> str:
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
    ctx = dict(IPAM)
    ctx["design_lab"] = {**IPAM["design_lab"], "oob_allow": oob_allow}
    ctx.update(lan_iface="eth0", oob_iface="eth1", lab_supernet=PHASE2["lab_supernet"])
    return env.from_string(NFT.read_text()).render(**ctx)


def _forward(text: str) -> list[str]:
    chain = text[text.index("chain forward {"):text.index("chain output {")]
    return [ln.strip() for ln in chain.splitlines() if ln.strip() and not ln.strip().startswith("#")]


def test_the_forward_chain_drops_the_range_before_anything_could_forward_it() -> None:
    rules = _forward(_render([]))
    drop = 'iifname "eth1" ip saddr 10.100.4.0/24 ip daddr 10.100.0.0/14 drop'
    idx = next(i for i, r in enumerate(rules) if r.startswith(drop))
    assert rules[idx - 1] == "ct state established,related accept", "only established flows go before the drop"
    for later in ('iifname "eth1" oifname "eth0" accept', 'iifname "eth1" oifname "eth1" accept'):
        assert any(r.startswith(later) for r in rules[idx + 1:]), f"{later} must come after the drop"
    admitted = [r for r in rules if "ip saddr 10.100.4.0/24" in r and " accept" in r]
    assert not admitted, f"with oob_allow empty nothing admits the range by name: {admitted}"


def test_the_home_lan_and_the_range_reach_each_other() -> None:
    """Home LAN -> range: the workstation rule (10.100.0.0/14 includes it). Range -> home LAN and internet: the lab ->
    internet rule after the drop, whose destination is outside the supernet. Both rules are the ones the rest of the lab
    uses, so the range needs none of its own."""
    rules = _forward(_render([]))
    assert any(r.startswith('iifname "eth0" oifname "eth1" ip saddr 192.168.68.0/22 accept') for r in rules)
    assert any(r.startswith('iifname "eth1" oifname "eth0" accept') for r in rules)
    assert ipaddress.ip_network(PHASE2["lab_supernet"]) == SUPERNET and RANGE.subnet_of(SUPERNET)
    assert not ipaddress.ip_network("192.168.68.0/22").overlaps(SUPERNET), "the drop must never catch the home LAN"


def test_an_allowed_host_is_admitted_before_the_drop() -> None:
    rules = _forward(_render(["iag-01"]))
    allow = 'iifname "eth1" ip saddr 10.100.4.0/24 ip daddr 10.100.0.80 accept comment "design-lab -> iag-01"'
    drop = next(i for i, r in enumerate(rules) if " drop" in r and "10.100.4.0/24" in r)
    assert rules.index(allow) == drop - 1


def _design_lab_tasks() -> list[dict]:
    return [t for t in PLAY["tasks"] if "design-lab" in (t.get("tags") or [])]


def test_the_gateway_goes_live_after_its_rules_and_its_boot_file_never_with_netplan_apply() -> None:
    tasks = _design_lab_tasks()
    names = [t["name"] for t in tasks]
    nft = next(i for i, t in enumerate(tasks) if "ansible.builtin.template" in t)
    flush = next(i for i, t in enumerate(tasks) if t.get("ansible.builtin.meta") == "flush_handlers")
    gw = next(i for i, t in enumerate(tasks) if "block" in t)
    assert nft < flush < gw, f"rules, then reload, then the gateway: {names}"
    block = tasks[gw]["block"]
    steps = [next(k for k in s if k.startswith("ansible.builtin.") or k == "block") for s in block]
    assert steps == ["ansible.builtin.command", "ansible.builtin.assert", "block", "ansible.builtin.command",
                     "ansible.builtin.command"], steps
    assert block[0]["ansible.builtin.command"] == "nft list chain inet filter forward"
    assert "ip daddr \" ~ lab_supernet ~ \" drop" in block[1]["ansible.builtin.assert"]["that"]
    boot = block[2]
    assert boot["block"][0]["ansible.builtin.copy"]["dest"] == "/etc/netplan/62-design-lab-gateway.yaml"
    assert boot["block"][1]["ansible.builtin.command"].startswith("netplan get ")
    assert boot["block"][1]["changed_when"] is False
    assert set(boot["block"][2]["ansible.builtin.assert"]["that"]) == {"oob_gw_cidr in boot_addresses",
                                                                       "design_lab_gw in boot_addresses"}
    assert boot["rescue"][0]["ansible.builtin.file"] == {"path": "/etc/netplan/62-design-lab-gateway.yaml",
                                                        "state": "absent"}
    add = block[4]
    assert add["ansible.builtin.command"] == "ip addr add {{ design_lab_gw }} dev {{ oob_iface }}"
    assert add["when"] == '("inet " ~ design_lab_gw ~ " ") not in design_lab_addr_now.stdout'
    assert "netplan apply" not in yaml.safe_dump(tasks)


def test_the_boot_file_renders_the_gateway_with_the_range_mask() -> None:
    gw_task = next(t for t in _design_lab_tasks() if "block" in t)
    assert gw_task["vars"]["design_lab_gw"] == "{{ design_lab.gateway }}/{{ design_lab.prefix.split('/')[1] }}"
    assert f"{IPAM['design_lab']['gateway']}/{IPAM['design_lab']['prefix'].split('/')[1]}" == "10.100.4.1/24"
    assert PHASE2["oob_prefix"] == "10.100.0.0/24" and PHASE2["oob_gw_ip"] == "10.100.0.1"


@pytest.mark.parametrize("needle", [
    "| 10.100.4.0/24 | **design-lab management**",
    "| 10.100.5.0/24 - 10.100.255.0/24 | Reserved for future management / service networks | Reserved |",
    "### 3.4 The design-lab management range: 10.100.4.0/24 (ADR 0091)",
])
def test_the_ip_plan_documents_the_range(needle: str) -> None:
    assert needle in IP_PLAN


def test_the_adr_exists() -> None:
    adr = next((ROOT / "docs" / "adr").glob("0091-*.md"))
    text = adr.read_text()
    assert re.search(r"^# 0091 — ", text, re.M) and "10.100.4.0/24" in text and "netplan apply" in text
