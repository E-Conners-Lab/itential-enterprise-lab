"""control-plane Studio B0 (its PID Amendment v3.1): svc-studio, the account Studio pick builds log in as.

itential/studio/roles.yaml is the role oracle. The exclusions below are written here independently of that file, so an
edit to the oracle cannot quietly hand the builds identity, session, server, adapter or application administration. The
play must keep the password out of the repo, and the Vault script must bind the AppRole to one path and one machine.
No lab access."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
ROLES = ROOT / "itential" / "studio" / "roles.yaml"
PLAY = ROOT / "ansible" / "playbooks" / "studio-access.yml"
TASK = ROOT / "ansible" / "playbooks" / "tasks" / "ldap-service-account.yml"
SCRIPT = ROOT / "scripts" / "studio-to-vault.py"
VERSIONS = ROOT / "itential" / "versions.yaml"



def _play_include() -> dict:
    tasks = yaml.safe_load(PLAY.read_text())[0]["tasks"]
    return next(t for t in tasks if "ansible.builtin.include_tasks" in t)


def _constants() -> dict:
    tree = ast.parse(SCRIPT.read_text())
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    try:
                        out[target.id] = ast.literal_eval(node.value)
                    except ValueError:
                        pass
                elif isinstance(target, ast.Tuple):
                    try:
                        for name, value in zip(
                            target.elts, ast.literal_eval(node.value)
                        ):
                            out[name.id] = value
                    except ValueError:
                        pass
    return out


def test_the_shared_task_knows_the_studio_kind() -> None:
    kind = yaml.safe_load(TASK.read_text())[0]["vars"]["svc_kinds"]["studio"]
    assert kind["oracle"] == "itential/studio/roles.yaml"
    assert kind["group_prefix"] == "studio-"
    assert kind["password_prefix"] == "SVC_STUDIO_"


def test_the_play_runs_the_studio_kind_without_a_fallback_group() -> None:
    include = _play_include()
    assert include["ansible.builtin.include_tasks"] == "tasks/ldap-service-account.yml"
    v = include["vars"]
    assert v["svc_kind"] == "studio" and v["svc_role_set"] == "prod"
    assert v["ldap_service_account_fallback"] is False
    play_vars = yaml.safe_load(PLAY.read_text())[0]["vars"]
    assert play_vars["studio_group"].startswith("studio-")
    assert play_vars["studio_password_env"].startswith("SVC_STUDIO_")


def test_the_password_goes_to_a_600_file_outside_the_repo_never_to_dot_env() -> None:
    play = yaml.safe_load(PLAY.read_text())[0]
    assert _play_include()["vars"]["env_file"] == "{{ studio_env_file }}"
    assert play["vars"]["studio_env_dir"].startswith(
        "{{ lookup('ansible.builtin.env', 'HOME') }}/.config/"
    )
    assert ".env" not in play["vars"]["studio_env_file"].replace("svc-studio.env", "")
    made = next(t for t in play["tasks"] if "ansible.builtin.file" in t)
    modes = {item["state"]: item["mode"] for item in made["loop"]}
    assert modes == {"directory": "0700", "touch": "0600"}
    guard = next(
        t
        for t in play["tasks"]
        if t["name"] == "The password file lives outside the repo"
    )
    assert any("realpath" in c for c in guard["ansible.builtin.assert"]["that"])


def test_the_vault_script_reads_one_path_from_one_machine_with_bound_secret_ids() -> None:
    """Lean B1 (owner, 2026-11-28): the client's secret ids last up to 30 days and are reusable, but only from the
    mini's address; the script's own probes stay single-use and short."""
    c = _constants()
    assert (
        c["SECRET_PATH"] == "studio/svc-studio"
        and c["ROLE"] == "studio-proxy"
        and c["POLICY"] == "itential-studio-proxy"  # lab-admin writes only itential-* policies
    )
    assert c["CLIENT_HOST"] == "mac-mini"
    assert c["SECRET_ID_TTL"] <= 30 * 24 * 3600 and c["TOKEN_MAX_TTL"] <= 600
    assert c["PROBE_SECRET_ID"] == {"ttl": 600, "num_uses": 1}
    text = SCRIPT.read_text()
    for field in (
        '"secret_id_num_uses": 0',  # reusable only because the next two bind it to the mini
        '"secret_id_bound_cidrs": [cidr]',
        '"token_bound_cidrs": [cidr]',
        '"token_policies": [POLICY]',
        'capabilities = ["read"]',
        '"cas": cas',
    ):
        assert field in text, field
    assert (
        "print(password" not in text
        and "print(secret" not in text
        and "print(role_tok" not in text
    )


def test_no_reader_role_already_reaches_the_studio_path() -> None:
    """studio/* must stay outside what the Platform's and the Gateway's AppRoles resolve."""
    approles = yaml.safe_load(VERSIONS.read_text())["vault"]["approles"]
    for name, role in approles.items():
        for path in role["policy_paths"]:
            assert not (
                "studio/svc-studio".startswith(path.rstrip("*")) and path.endswith("*")
            ), name
            assert path != "studio/svc-studio", name


# --- make studio-disable / studio-enable (owner decision at the B0 gate, 2026-11-27) ---------------------------------
STATE_PLAY = ROOT / "ansible" / "playbooks" / "studio-state.yml"
MAKEFILE = ROOT / "Makefile"


def _state_tasks() -> list[dict]:
    return yaml.safe_load(STATE_PLAY.read_text())[0]["tasks"]


def _writes() -> list[dict]:
    return [
        t
        for t in _state_tasks()
        if "ansible.builtin.uri" in t and t["ansible.builtin.uri"].get("method") in ("PATCH", "POST", "PUT", "DELETE")
    ]


def test_the_state_play_writes_only_the_studio_account_and_group() -> None:
    urls = {t["ansible.builtin.uri"]["url"].split("}}", 1)[1] for t in _writes()}
    assert urls == {
        "/login",
        "/authorization/accounts/{{ sts_account[0]._id }}",
        "/authorization/accounts/{{ sts_account[0]._id }}/forceLogout",
        "/authorization/groups/{{ sts_group[0]._id }}",
    }
    guard = _state_tasks()[0]["ansible.builtin.assert"]["that"]
    assert "studio_state | default('') in ['disabled', 'enabled']" in guard
    assert "studio_group is match('studio-')" in guard
    play_vars = yaml.safe_load(STATE_PLAY.read_text())[0]["vars"]
    assert play_vars["studio_user"] == "svc-studio" and play_vars["studio_group"] == "studio-builders"


def test_disable_makes_the_account_inactive_ends_its_sessions_and_empties_the_group() -> None:
    by_name = {t["name"]: t for t in _writes()}
    inactive = next(t for n, t in by_name.items() if n.startswith("Account inactive"))
    assert inactive["ansible.builtin.uri"]["body"] == {"updates": {"inactive": True}}
    assert inactive["when"].startswith("studio_state == 'disabled'")
    logout = by_name["Its sessions ended"]
    assert logout["when"] == "studio_state == 'disabled'"
    roles = next(t for n, t in by_name.items() if n.startswith("Studio group holds no roles"))
    assert roles["ansible.builtin.uri"]["body"] == {"updates": {"assignedRoles": []}}
    assert roles["when"].startswith("studio_state == 'disabled'")
    active = next(t for n, t in by_name.items() if n.startswith("Account active again"))
    assert active["ansible.builtin.uri"]["body"] == {"updates": {"inactive": False}}
    assert active["when"].startswith("studio_state == 'enabled'")


def test_the_end_state_check_fails_when_the_platform_did_not_do_it() -> None:
    import jinja2

    check = next(t for t in _state_tasks() if t["name"] == "The end state is what was asked")
    env = jinja2.Environment()
    env.filters["bool"] = lambda v: v if isinstance(v, bool) else str(v).lower() in ("true", "yes", "1")  # Ansible's

    def holds(state: str, inactive: bool, roles: int) -> bool:
        ctx = {"studio_state": state, "acct": {"inactive": inactive}, "grp": {"assignedRoles": [{}] * roles}}
        return all(env.compile_expression(c)(**ctx) for c in check["ansible.builtin.assert"]["that"])

    assert holds("disabled", True, 0)
    assert not holds("disabled", False, 0)  # PATCH ignored: still active
    assert not holds("disabled", True, 3)  # roles still on the group
    assert holds("enabled", False, 3)
    assert not holds("enabled", True, 3)


def test_the_make_targets_pass_the_state_and_enable_restores_roles_through_studio_access() -> None:
    text = MAKEFILE.read_text()
    disable = text.split("\nstudio-disable:", 1)[1].split("\n\n", 1)[0]
    enable = text.split("\nstudio-enable:", 1)[1].split("\n\n", 1)[0]
    assert "playbooks/studio-state.yml -e studio_state=disabled" in disable
    assert "playbooks/studio-state.yml -e studio_state=enabled" in enable and "$(MAKE) studio-access" in enable
    assert "studio-to-vault.py --login-check" in text


def test_the_login_check_prints_statuses_only_and_logs_out_a_token_it_gets() -> None:
    text = SCRIPT.read_text()
    body = text.split("def login_check()", 1)[1].split("\ndef ", 1)[0]
    assert "print(" in body
    for leak in ("print(creds", "print(token", "print(raw", "print(secret", "print(role_tok"):
        assert leak not in body, leak
    assert '"/logout"' in body or "/logout" in body
    assert "secret_id_num_uses" not in body  # it mints from the existing single-use role, it never widens it




# --- Builder without administration (owner decision 2026-11-28) ------------------------------------------------------
# The narrow role could not build what the Studio cards recommend, so svc-studio is a builder like svc-mcp: every role
# but identity, session, server, adapter and application administration. Written here independently of both oracles.
ADMIN_ROLES = {
    "Authorization/admin", "UserManagement/admin", "AdminEssentials/admin", "OAuth/admin", "SSO/admin",
    "SSOGroupMappings/admin", "Customization/admin", "Profiles/admin", "Server/admin", "Indexes/admin", "LDAP/admin",
    "Adapters/admin", "Applications/admin",
}
MCP_ROLES = ROOT / "itential" / "mcp" / "roles.yaml"
OBJECT_TASK = ROOT / "ansible" / "playbooks" / "tasks" / "studio-object-access.yml"
AUTOMATION_TASK = ROOT / "ansible" / "playbooks" / "tasks" / "automation-access.yml"
ASSETS_TASK = ROOT / "ansible" / "playbooks" / "tasks" / "platform-assets.yml"


def _keys(entries: list[dict]) -> set[str]:
    return {f"{e['provenance']}/{e['name']}" for e in entries}


def _uri_writes(tasks: list[dict]) -> list[dict]:
    return [
        t for t in tasks
        if "ansible.builtin.uri" in t and t["ansible.builtin.uri"].get("method", "GET") in {"PUT", "PATCH", "POST", "DELETE"}
        and not t["ansible.builtin.uri"]["url"].endswith(("/login", "/logout"))
    ]


def test_the_oracle_is_an_exclude_half_with_exactly_the_administration_roles() -> None:
    prod = yaml.safe_load(ROLES.read_text())["prod"]
    assert set(prod) == {"group", "exclude"}
    assert prod["group"] == "studio-builders"
    assert _keys(prod["exclude"]) == ADMIN_ROLES
    # the same set svc-mcp is held to, so the two builder accounts cannot drift apart
    assert _keys(prod["exclude"]) == _keys(yaml.safe_load(MCP_ROLES.read_text())["prod"]["exclude"])


def test_the_play_checks_every_excluded_role_exists_before_the_account() -> None:
    tasks = yaml.safe_load(PLAY.read_text())[0]["tasks"]
    names = [x["name"] for x in tasks]
    exists = next(i for i, n in enumerate(names) if n.startswith("Every role the oracle excludes exists"))
    account = names.index("Put svc-studio in the studio-builders group")
    objects = next(i for i, t in enumerate(tasks) if t.get("ansible.builtin.include_tasks") == "tasks/studio-object-access.yml")
    assert exists < account < objects
    assert not any("custom role" in n.lower() for n in names), "the narrow custom role is gone"
    that = "\n".join(tasks[exists]["ansible.builtin.assert"]["that"])
    assert "absent | length == 0" in that and "json.total" in that


def test_object_access_writes_only_the_group_on_the_cluster_agents_project_and_requested_inventories() -> None:
    tasks = yaml.safe_load(OBJECT_TASK.read_text())
    writes = _uri_writes(tasks)
    by_target = {}
    for t in writes:
        u = t["ansible.builtin.uri"]
        by_target[(u["method"], u["url"].split("}}/", 1)[1].split("/{{", 1)[0])] = t
    assert set(by_target) == {
        ("PUT", "gateway_manager/v1/gateways"),
        ("PATCH", "agent-project-service/agents"),
        ("PATCH", "agent-project-service/projects"),
        ("DELETE", "inventory_manager/v1/inventories"),
    }
    payload = by_target[("PUT", "gateway_manager/v1/gateways")]["ansible.builtin.uri"]["body"]["payload"]
    assert set(payload) == {"cluster_id", "enabled", "readonly", "description", "certificates", "groups"}
    delete = by_target[("DELETE", "inventory_manager/v1/inventories")]
    assert delete["when"] == "studio_recreate_inventories | default(false) | bool"
    agents = by_target[("PATCH", "agent-project-service/agents")]
    assert "item.name not in skills_lab.agents" in agents["when"], "the eval agents stay the eval group's alone"
    assert tasks[-1]["ansible.builtin.include_tasks"] == "tasks/automation-access.yml"
    text = OBJECT_TASK.read_text()
    assert all(w in text for w in ("gw_missing", "agent_missing", "project_missing"))


def test_versions_give_the_group_read_and_write_on_production_automations_only() -> None:
    v = yaml.safe_load(VERSIONS.read_text())
    assert v["studio_access"] == {"group": "studio-builders"}
    access = v["automation_access"]
    assert "studio-builders" in access["read"]["prod"] and "studio-builders" not in access["read"]["dev"]
    assert access["write"] == ["admin_group"]
    assert access["write_builders"] == {"prod": ["studio-builders"], "dev": []}


def test_automation_access_adds_builders_to_write_except_on_the_eval_automations() -> None:
    text = AUTOMATION_TASK.read_text()
    assert "automation_access.write_builders[aac_tier]" in text
    assert text.count("aac_write_builders") >= 4  # resolved once; used by the name check, the PATCH and the proof
    assert "aac_eval_names" in text and "aac_skip" in text  # eval automations excluded; absent Studio group skipped


def test_the_replay_creates_both_inventories_with_the_studio_group_once_it_exists() -> None:
    assets = ASSETS_TASK.read_text()
    assert assets.count("else pa_prod_groups)) }}") == 2
    assert "[mcp_access.group] + ([studio_access.group] if studio_access is defined" in assets


def test_the_role_check_proves_administration_is_refused_and_gateway5_is_visible() -> None:
    text = SCRIPT.read_text()
    assert "_oracle_methods" not in text and "ROLE_FORBIDDEN_PREFIXES" not in text
    tree = ast.parse(text)
    consts = {
        n.targets[0].id: ast.literal_eval(n.value)
        for n in tree.body
        if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) and n.targets[0].id.startswith("ROLE_")
    }
    covered = {name for *_, name in consts["ROLE_REFUSED_PROBES"]}
    # listing accounts is a read a builder role holds (measured 2026-11-28: 200); changing one is administration
    assert covered == {"Authorization.updateAccount", "Authorization.updateGroup", "Adapters.stopAdapter",
                       "Applications.stopApplication"}
    for method, path, body, name in consts["ROLE_REFUSED_PROBES"]:
        # a probe a wrong role allowed must still change nothing: it names something that does not exist
        assert method == "GET" or "studio-role-check-absent" in path + json.dumps(body) or "000000000000000000000000" in path, name
    assert all(m == "GET" for m, _, _ in consts["ROLE_ALLOWED_PROBES"]), "allowed probes only read"
    assert ("/gateway_manager/v1/gateways", "results") in consts["ROLE_VISIBLE_PROBES"]
    assert "REFUSED = (401, 403)" in text
    body = text.split("def role_check()", 1)[1].split("\ndef ", 1)[0]
    assert '_platform("POST", "/logout", token)' in body and "finally:" in body
    for leak in ("print(creds", "print(token", "print(raw"):
        assert leak not in body, leak


def test_make_studio_access_can_recreate_inventories_and_the_gateway_play_is_folded_in() -> None:
    text = MAKEFILE.read_text()
    target = text.split("\nstudio-access:", 1)[1].split("\n\n", 1)[0]
    assert "playbooks/studio-access.yml" in target and "studio_recreate_inventories=true" in target
    assert "studio-gateway-access" not in text
    assert not (ROOT / "ansible" / "playbooks" / "studio-gateway-access.yml").exists()


def test_the_shared_task_has_no_studio_only_deny_exception() -> None:
    assert "deny_except" not in TASK.read_text()


# verify S17.2 (verify/netclawcheck.py gbac) failed after studio-access on 2026-11-28: it held every automation's write
# to admin_group alone and did not know the eval_jobs automations. Run it against a fake Platform.
def _netclawcheck():
    import importlib.util

    spec = importlib.util.spec_from_file_location("netclawcheck", ROOT / "verify" / "netclawcheck.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _FakeAdmin:
    def __init__(self, autos: list[dict]) -> None:
        self.autos = autos

    def req(self, method: str, path: str, *args, **kwargs):
        if path.startswith("/authorization/groups"):
            names = {n for a in self.autos for side in ("read", "write") for n in a["gbac"][side]}
            return 200, {"results": [{"_id": n, "name": n} for n in sorted(names)]}
        return 200, {"data": self.autos}


def _autos(builder_write: bool) -> list[dict]:
    v = yaml.safe_load(VERSIONS.read_text())
    access, ev = v["automation_access"], v["eval_access"]
    base = list(access["read"]["prod"])
    plain_write = ["admin_group"] + (access["write_builders"]["prod"] if builder_write else [])
    return [
        {"name": "A Studio-built automation", "gbac": {"read": base, "write": plain_write}},
        {"name": access["netclaw"][0], "gbac": {"read": base + [v["netclaw"]["group"]], "write": plain_write}},
        {"name": access["eval"][0], "gbac": {"read": ["admin_group", ev["run"]["group"]], "write": ["admin_group"]}},
        {"name": access["eval_runner"][0], "gbac": {"read": ["admin_group", ev["approve"]["group"]], "write": ["admin_group"]}},
        {"name": access["eval_jobs"][0], "gbac": {"read": ["admin_group", ev["jobs"]["group"]], "write": ["admin_group"]}},
    ]


def test_verify_gbac_accepts_builder_write_and_the_eval_jobs_automations(monkeypatch) -> None:
    mod = _netclawcheck()
    monkeypatch.setattr(mod, "logins", lambda tier: (None, _FakeAdmin(_autos(builder_write=True))))
    mod.gbac("prod")


def test_verify_gbac_still_fails_an_automation_without_the_builder_write(monkeypatch) -> None:
    import pytest

    mod = _netclawcheck()
    monkeypatch.setattr(mod, "logins", lambda tier: (None, _FakeAdmin(_autos(builder_write=False))))
    with pytest.raises(AssertionError, match="gbac differs"):
        mod.gbac("prod")
