"""ADR 0092: Vault access for the separate design-lab project.

One policy over design-lab's own KV subtree (its _platform/ branch read-only), one AppRole per client Mac bound to that
Mac's address, tokens of an hour at most, delivered to the Mac's Keychain without a secret in argv or a file. The
policy text and the AppRole settings are held here independently of the task file that writes them, and the play's
live proof (own role in, others refused, capabilities exactly as written) is held to what it must assert. No lab access.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
VERSIONS = yaml.safe_load((ROOT / "itential" / "versions.yaml").read_text())
VAULT = VERSIONS["vault"]
DL = VAULT["design_lab"]
IPAM = yaml.safe_load((ROOT / "topology" / "ipam.yaml").read_text())
PLAYS = ROOT / "ansible" / "playbooks"
TASKS_PATH = PLAYS / "tasks" / "vault-design-lab.yml"
TASKS = yaml.safe_load(TASKS_PATH.read_text())
SCRIPT = ROOT / "scripts" / "design-lab-client.sh"
MAKEFILE = (ROOT / "Makefile").read_text()
LAB_ID = re.compile(r"^[a-z][a-z0-9]{1,7}$")  # design-lab spec 05

# The policy, written here independently of the task file: design-lab's subtree read/write (KV v2 data and metadata),
# its _platform/ branch read-only, nothing else.
WANT_POLICY = [
    ('lab/data/design-lab/*', ["create", "read", "update", "patch", "delete"]),
    ('lab/metadata/design-lab/*', ["read", "list", "delete"]),
    ('lab/data/design-lab/_platform/*', ["read"]),
    ('lab/metadata/design-lab/_platform/*', ["read", "list"]),
]


def _task(name: str) -> dict:
    return next(t for t in TASKS if t["name"] == name)


def _rendered_policy() -> str:
    text = _task("The design-lab policy text")["ansible.builtin.set_fact"]["dl_policy"]
    return (text.replace("{{ dl_kv }}", VAULT["kv_mount"]).replace("{{ dl.path }}", DL["path"])
            .replace("{{ dl.platform_path }}", DL["platform_path"]))


def _parsed_policy() -> list[tuple[str, list[str]]]:
    rules = re.findall(r'^path "([^"]+)" \{ capabilities = \[([^\]]*)\] \}$', _rendered_policy(), re.M)
    return [(p, [c.strip().strip('"') for c in caps.split(",")]) for p, caps in rules]


def _acl(path: str) -> list[str]:
    """Vault's rule for glob paths, as far as these four use it: of the patterns that match, the one whose wildcard
    comes latest (the longest prefix) is the only one applied; no match is deny."""
    matches = [(p, caps) for p, caps in _parsed_policy() if path.startswith(p.rstrip("*"))]
    if not matches:
        return ["deny"]
    return max(matches, key=lambda m: len(m[0]))[1]


def test_the_settings_are_ones_the_admin_login_may_write_and_tokens_last_an_hour_at_most() -> None:
    lab_admin = yaml.safe_load((PLAYS / "vault-prod-config.yml").read_text())[0]["vars"]["lab_admin_policy"]
    assert 'path "sys/policies/acl/itential-*"' in lab_admin and DL["policy"].startswith("itential-")
    assert 'path "auth/{{ vault.approle_mount }}/role/*"' in lab_admin, "lab-admin writes AppRole roles"
    assert DL["policy"] == "itential-design-lab"
    assert 0 < DL["token_ttl"] <= DL["token_max_ttl"] <= 3600, "design-lab's token lives an hour at most"
    assert DL["approle_prefix"] == "design-lab-" != VAULT["mcp_tokens"]["approle_prefix"]
    assert DL["keychain_service"] == "design-lab-vault"
    assert DL["wrap_ttl"] == VAULT["mcp_tokens"]["wrap_ttl"]


def test_the_paths_are_one_subtree_and_the_platform_branch_can_never_be_a_lab() -> None:
    assert DL["path"] == "design-lab"
    assert DL["platform_path"] == f"{DL['path']}/_platform"
    assert DL["platform_entries"] == ["eve", "netbox", "itential"]
    assert not LAB_ID.match(DL["platform_path"].rsplit("/", 1)[1]), "_platform must never be a valid lab id"
    for taken in VAULT["secrets"]:
        assert not taken.startswith(DL["path"]), f"{taken} is seeded from .env inside design-lab's subtree"


def test_every_client_is_a_recorded_mcp_client_machine_with_a_reservation() -> None:
    clients = {c["hostname"]: c for c in IPAM["home_lan"]["mcp_clients"]}
    assert DL["clients"], "at least the Mac Mini"
    assert set(DL["clients"]) <= set(clients), f"not in home_lan.mcp_clients: {set(DL['clients']) - set(clients)}"
    assert "mac-mini" in DL["clients"], "the play proves the binding from the Mac Mini"
    for name in DL["clients"]:
        assert clients[name]["dhcp_reservation"] is True, f"{name}: the binding needs a stable address"


def test_the_policy_is_exactly_the_four_rules() -> None:
    assert _parsed_policy() == WANT_POLICY


@pytest.mark.parametrize(("path", "caps"), [
    ("lab/data/design-lab/edge01/automation", ["create", "read", "update", "patch", "delete"]),
    ("lab/data/design-lab/edge01/ike-psk", ["create", "read", "update", "patch", "delete"]),
    ("lab/metadata/design-lab/edge01/automation", ["read", "list", "delete"]),
    ("lab/metadata/design-lab/", ["read", "list", "delete"]),
    ("lab/data/design-lab/_platform/eve", ["read"]),
    ("lab/data/design-lab/_platform/netbox", ["read"]),
    ("lab/metadata/design-lab/_platform/eve", ["read", "list"]),
    ("lab/data/devices/automation", ["deny"]),
    ("lab/data/services/netbox", ["deny"]),
    ("lab/data/aws/terraform", ["deny"]),
    ("lab/destroy/design-lab/edge01/automation", ["deny"]),
    ("sys/policies/acl/itential-design-lab", ["deny"]),
])
def test_what_the_policy_grants(path: str, caps: list[str]) -> None:
    assert _acl(path) == caps


def test_each_role_is_bound_to_its_own_address_and_never_expires_or_runs_out() -> None:
    task = _task("AppRole per design-lab client, bound to its address")
    body = task["vars"]["wanted"]
    assert task["vars"]["cidr"] == "{{ item.item.address }}/32"
    assert body == {
        "token_policies": ["{{ dl.policy }}"],
        "token_ttl": "{{ dl.token_ttl }}",
        "token_max_ttl": "{{ dl.token_max_ttl }}",
        "secret_id_ttl": 0,
        "secret_id_num_uses": 0,
        "secret_id_bound_cidrs": ["{{ cidr }}"],
        "token_bound_cidrs": ["{{ cidr }}"],
    }
    assert task["ansible.builtin.uri"]["url"].endswith("/role/{{ dl.approle_prefix }}{{ item.item.hostname }}")
    assert "item.json.data.token_max_ttl != dl.token_max_ttl" in task["when"]


def test_the_proof_runs_from_here_and_asserts_the_policy_live() -> None:
    who = _task("Only this workstation's own design-lab role logs in from here")
    assert who["ansible.builtin.assert"]["that"] == "(item.1 == 200) == (item.0 == dl_ws)"
    live = _task("The login holds only the design-lab policy, for an hour at most, and may do exactly what the policy says")
    that = "\n".join(live["ansible.builtin.assert"]["that"])
    for needle in ("(s.policies | sort) == (['default', dl.policy] | sort)", "s.ttl | int <= dl.token_max_ttl",
                   "s.creation_ttl | int <= dl.token_max_ttl",
                   "c[dl_kv ~ '/data/' ~ dl.platform_path ~ '/eve'] == ['read']",
                   "c[dl_kv ~ '/data/devices/automation'] == ['deny']",
                   "c[dl_kv ~ '/data/services/netbox'] == ['deny']",
                   "c['sys/policies/acl/' ~ dl.policy] == ['deny']"):
        assert needle in that, needle
    names = [t["name"] for t in TASKS]
    assert names.index("The test login's token revoked") > names.index(live["name"])
    assert names[-1] == "The design-lab test secret IDs destroyed"


def test_every_task_that_carries_a_token_or_secret_id_hides_its_output() -> None:
    for t in TASKS:
        if "ansible.builtin.assert" in t or "ansible.builtin.set_fact" in t and "dl_ws_token" not in str(t):
            continue
        body = yaml.safe_dump(t)
        if re.search(r"vault_token|dl_ws_token|secret_id|dl_logins|dl_test_ids", body):
            assert t.get("no_log") is True, t["name"]


def test_the_play_includes_it_under_its_own_tag_and_make_runs_it_with_the_admin_login() -> None:
    play = yaml.safe_load((PLAYS / "vault-prod-config.yml").read_text())[0]
    inc = next(t for t in play["tasks"] if t["name"] == "The design-lab policy and client roles")
    assert inc["ansible.builtin.include_tasks"] == {"file": "tasks/vault-design-lab.yml", "apply": {"tags": ["design-lab"]}}
    assert inc["tags"] == ["design-lab"]
    recipe = MAKEFILE.split("\nvault-design-lab:", 1)[1].split("\n\n", 1)[0]
    assert "playbooks/vault-prod-config.yml --tags design-lab" in recipe
    assert "VAULT_ADMIN_FILE" in recipe and "scripts/vault-prod.sh snapshot" in recipe
    for target in ("design-lab-enrol", "design-lab-wrap", "design-lab-revoke", "design-lab-check"):
        assert re.search(rf"^{target}: ## ", MAKEFILE, re.M), target


def _constants() -> dict[str, str]:
    return dict(re.findall(r"^([A-Z_]+)=([^\s$]+)$", SCRIPT.read_text(), re.M))


def test_the_client_script_matches_versions_yaml() -> None:
    c = _constants()
    assert f"https://{c['VAULT_HOST']}:{c['VAULT_PORT']}" == VAULT["prod"]["url"]
    assert c["VAULT_VIP"] == VAULT["prod"]["vip"]
    assert c["APPROLE_MOUNT"] == VAULT["approle_mount"]
    assert c["APPROLE_PREFIX"] == DL["approle_prefix"]
    assert c["KV_MOUNT"] == VAULT["kv_mount"] and c["KV_PATH"] == DL["path"] and c["PLATFORM_PATH"] == DL["platform_path"]
    assert c["WRAP_TTL"] == DL["wrap_ttl"] and c["KEYCHAIN_SERVICE"] == DL["keychain_service"]
    assert os.access(SCRIPT, os.X_OK)


def test_the_client_script_keeps_secrets_out_of_argv_and_files_and_never_prints_a_token() -> None:
    script = SCRIPT.read_text()
    code = "\n".join(ln for ln in script.splitlines() if not ln.lstrip().startswith("#"))
    assert "<<<" not in code and "<<" not in code.replace("<<<", ""), "no here-strings or heredocs"
    assert "| security -i" in code and "security add-generic-password" not in code
    assert "X-Vault-Token: %s" in code and "-H @<(printf" in code
    assert script.startswith("#!/bin/bash") and "\nset -eu\n" in script
    for name in ("sid", "vt", "at", "wt"):
        assert re.search(rf"unset [a-z ]*\b{name}\b", code), name
    assert "\n  token)" not in code, "design-lab logs in itself; this script never hands out a token"
    shown = [ln for ln in code.splitlines()
             if re.search(r"jget (data\.secret_id|data\.role_id|auth\.client_token|wrap_info\.token)", ln)]
    for ln in shown:
        assert "=$(" in ln or "wrap_info.token" in ln, ln
    assert sum("wrap_info.token" in ln for ln in shown) == 1
    assert "revoke-self" in code, "check revokes the token it took"


def test_the_adr_exists() -> None:
    adr = next((ROOT / "docs" / "adr").glob("0092-*.md"))
    text = adr.read_text()
    assert re.search(r"^# 0092 — ", text, re.M) and "itential-design-lab" in text and "_platform" in text
