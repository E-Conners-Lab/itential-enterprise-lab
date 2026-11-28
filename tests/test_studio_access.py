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


# The B0 gate's include list, written here independently of itential/studio/roles.yaml: what B0 actually called.
NARROW = {
    "AutomationStudio/getProjects", "AutomationStudio/getProject", "AutomationStudio/exportProject",
    "AutomationStudio/importProject", "AutomationStudio/updateProject", "AutomationStudio/deleteProject",
    "AutomationStudio/getWorkflows", "AutomationStudio/getWorkflowDetailedByName", "AutomationStudio/getAppsAndAdapters",
    "AutomationStudio/getTemplates", "WorkflowBuilder/getTasksList", "WorkFlowEngine/validateWorkflowObject",
    "OperationsManager/startJob", "OperationsManager/getJobs", "OperationsManager/getJob",
    "OperationsManager/getAutomations", "OperationsManager/getTriggers",
    "GatewayManager/runCode", "GatewayManager/sendCommand", "WorkFlowEngine/query", "WorkFlowEngine/validateJsonSchema",
    "lab-netbox:1.0.0/dcim_devices_list",
    "ConfigurationManager/getDevicesFiltered", "ConfigurationManager/getDeviceGroups",
    "ConfigurationManager/getBackedUpDevices", "ConfigurationManager/getBackups", "ConfigurationManager/getDeviceBackupById",
    "GatewayManager/getGateways", "GatewayManager/getServices", "GatewayManager/getAllActiveClients",
    "Health/getAdaptersHealth", "Health/getApplicationsHealth", "Integrations/getIntegrations",
    "IntegrationModels/getIntegrationModels", "InventoryManager/getInventories", "LifecycleManager/getResourceModelsHttp",
    "AgentProjectService/listAccessibleAgentNames", "AgentProjectService/listProfiles", "JsonForms/getForms",
    "MOP/listTemplates", "MOP/listAnalyticTemplates", "Jst/searchTransformations",
}


def _narrow_methods() -> set[str]:
    prod = yaml.safe_load(ROLES.read_text())["prod"]
    return {f"{m['provenance']}/{m['name']}" for role in prod["custom"] for m in role["methods"]}


# Gateway Manager filters gateways and services by group AND by its own built-in roles (group-based access on top of
# RBAC): the custom role's getGateways answered 200 with 0 gateways even with the group on the cluster (2026-11-28).
# The owner accepted these two built-ins that day; written here independently of the oracle.
GATEWAY_BUILTINS = [
    {"provenance": "GatewayManager", "name": "gateway:read"},
    {"provenance": "GatewayManager", "name": "service:run"},
]


def test_the_oracle_is_one_custom_role_with_exactly_the_b0_include_list() -> None:
    prod = yaml.safe_load(ROLES.read_text())["prod"]
    assert set(prod) == {"group", "builtin", "builtin_methods", "custom", "deny", "deny_except"}
    assert prod["group"] == "studio-builders" and prod["builtin"] == GATEWAY_BUILTINS
    assert [r["name"] for r in prod["custom"]] == ["studio-build"]
    assert _narrow_methods() == NARROW
    assert not any("*" in m for m in _narrow_methods()), "exact names, no globs"


def test_the_include_list_holds_no_device_change_identity_or_platform_control() -> None:
    for key in _narrow_methods():
        provenance, name = key.split("/", 1)
        assert provenance not in {"Authorization", "UserManagement", "AdminEssentials", "Adapters", "Applications",
                                  "Server", "LDAP", "SSO", "OAuth", "Indexes", "Profiles", "Customization"}, key
        assert "admin" not in name.lower() and not name.startswith(("apply", "RunCommand", "push", "set")), key
        if provenance == "ConfigurationManager":
            assert name.startswith("get"), f"Configuration Manager reads only: {key}"
        if provenance == "MOP":
            assert name.startswith("list"), f"MOP reads only: {key}"
        if provenance.lower().startswith(("lab-netbox", "netbox", "servicenow", "lab-servicenow")):
            assert name.endswith("_list") or name.startswith("get"), f"integration reads only: {key}"
        if any(w in name.lower() for w in ("create", "update", "delete", "import", "start")):
            assert key in {"AutomationStudio/importProject", "AutomationStudio/updateProject",
                           "AutomationStudio/deleteProject", "OperationsManager/startJob"}, key


def test_the_deny_list_keeps_built_in_write_and_identity_roles_out() -> None:
    deny = {f"{d['provenance']}/{d['name']}" for d in yaml.safe_load(ROLES.read_text())["prod"]["deny"]}
    assert {"*/admin", "*/apiwrite", "*/*:write", "Authorization/*", "ConfigurationManager/*", "MOP/*"} <= deny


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


def test_studio_access_creates_the_custom_role_from_the_oracle_before_the_account() -> None:
    tasks = yaml.safe_load(PLAY.read_text())[0]["tasks"]
    names = [x["name"] for x in tasks]
    create = names.index("The custom role, created when absent or reset to the oracle when it differs")
    proof = names.index("The custom role exists once with exactly the oracle's methods")
    account = names.index("Put svc-studio in the studio-builders group")
    assert create < proof < account
    assert not any("excludes" in n for n in names), "the exclude-half check is gone"
    body = tasks[create]["ansible.builtin.uri"]["body"]
    assert "'provenance': 'Custom'" in body and "allowedMethods" in json.dumps(tasks[create]["vars"]["doc"])


def test_the_role_check_probes_are_refusal_safe_and_cover_the_dangerous_methods() -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location("s2v", SCRIPT)
    text = SCRIPT.read_text()
    tree = ast.parse(text)
    consts = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and node.targets[0].id.startswith("ROLE_"):
            consts[node.targets[0].id] = ast.literal_eval(node.value)
    refused = consts["ROLE_REFUSED_PROBES"]
    covered = {name for *_, name in refused}
    assert {"ConfigurationManager.applyDeviceConfig", "MOP.RunCommand", "AutomationStudio.adminDeleteProject",
            "Authorization.getAccounts", "Adapters.stopAdapter", "Applications.stopApplication"} <= covered
    for method, path, body, name in refused:
        # a probe that a wrong role allowed must still change nothing: it names something that does not exist
        assert method == "GET" or "studio-role-check-absent" in path + json.dumps(body) or "000000000000000000000000" in path, name
    assert all(m == "GET" for m, _, _ in consts["ROLE_ALLOWED_PROBES"]), "allowed probes only read"
    assert {"applyDeviceConfig", "RunCommand", "createIncident", "dcim_devices_create"} <= set(consts["ROLE_FORBIDDEN_PREFIXES"])
    assert "REFUSED = (401, 403)" in text
    body = text.split("def role_check()", 1)[1].split("\ndef ", 1)[0]
    assert '_platform("POST", "/logout", token)' in body and "finally:" in body
    for leak in ("print(creds", "print(token", "print(raw"):
        assert leak not in body, leak
    del spec


GATEWAY_PLAY = ROOT / "ansible" / "playbooks" / "studio-gateway-access.yml"


def _uri_tasks(play: Path) -> list[dict]:
    doc = yaml.safe_load(play.read_text())
    return [t["ansible.builtin.uri"] for t in doc[0]["tasks"] if "ansible.builtin.uri" in t]


def test_gateway_access_writes_only_the_group_on_the_gateway5_cluster() -> None:
    """Least privilege: one PUT on the cluster, the six fields read back, the group appended; no service group,
    inventory or agent write (the cluster's default service group takes the cluster's groups by itself)."""
    writes = [
        u
        for u in _uri_tasks(GATEWAY_PLAY)
        if u.get("method", "GET") in {"PUT", "PATCH", "POST", "DELETE"} and not u["url"].endswith(("/login", "/logout"))
    ]
    assert len(writes) == 1
    (put,) = writes
    assert put["method"] == "PUT" and "gateway_manager/v1/gateways/" in put["url"]
    payload = put["body"]["payload"]
    assert set(payload) == {"cluster_id", "enabled", "readonly", "description", "certificates", "groups"}
    assert "studio_group" in payload["groups"] and "item.groups" in payload["groups"]


def test_gateway_access_targets_only_the_gateway5_cluster_and_proves_it() -> None:
    text = GATEWAY_PLAY.read_text()
    assert "stack.gateway5_cluster_id" in text
    assert "inventory_manager/v1/inventories/" not in text  # inventories are reported, never changed
    assert "ansible.builtin.assert" in text and "gw_missing" in text and "default_sg_missing" in text


def test_gateway_access_names_the_same_group_as_studio_access() -> None:
    group = yaml.safe_load(PLAY.read_text())[0]["vars"]["studio_group"]
    assert yaml.safe_load(GATEWAY_PLAY.read_text())[0]["vars"]["studio_group"] == group == "studio-builders"


def test_the_make_target_runs_the_gateway_play() -> None:
    makefile = (ROOT / "Makefile").read_text()
    assert "studio-gateway-access:" in makefile and "playbooks/studio-gateway-access.yml" in makefile


def test_the_built_in_roles_bring_only_gateway_manager_reads_and_runs() -> None:
    """builtin_methods is what the two built-ins measured on the Platform (make studio-role-check); the role check holds
    the account to the custom methods plus these, exactly."""
    prod = yaml.safe_load(ROLES.read_text())["prod"]
    for key in prod["builtin_methods"]:
        provenance, name = key.split("/", 1)
        assert provenance == "GatewayManager", key
        assert "admin" not in name.lower(), key
        assert not name.startswith(("create", "update", "delete", "apply", "push", "set", "import", "add", "remove")), key


def test_studio_access_allows_exactly_the_two_gateway_built_ins() -> None:
    tasks = yaml.safe_load(PLAY.read_text())[0]["tasks"]
    check = next(x for x in tasks if x["name"].startswith("The oracle names studio-builders"))
    that = "\n".join(check["ansible.builtin.assert"]["that"])
    assert "sta_oracle.builtin | length == 0" not in that
    assert "['GatewayManager/gateway:read', 'GatewayManager/service:run']" in that


def test_the_role_check_counts_the_built_ins_and_proves_gateway5_is_visible() -> None:
    text = SCRIPT.read_text()
    oracle_fn = text.split("def _oracle_methods()", 1)[1].split("\ndef ", 1)[0]
    assert 'oracle["builtin_methods"]' in oracle_fn
    body = text.split("def role_check()", 1)[1].split("\ndef ", 1)[0]
    assert "ROLE_VISIBLE_PROBES" in body
    tree = ast.parse(text)
    visible = next(
        ast.literal_eval(n.value) for n in tree.body
        if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) and n.targets[0].id == "ROLE_VISIBLE_PROBES"
    )
    assert ("/gateway_manager/v1/gateways", "results") in visible


def test_the_deny_list_keeps_run_roles_out_but_the_one_approved_exception() -> None:
    prod = yaml.safe_load(ROLES.read_text())["prod"]
    deny = {f"{d['provenance']}/{d['name']}" for d in prod["deny"]}
    assert "*/*:run" in deny, "every other *:run role stays denied"
    assert [f"{d['provenance']}/{d['name']}" for d in prod["deny_except"]] == ["GatewayManager/service:run"]


def test_the_shared_task_exempts_only_listed_built_ins_by_exact_key() -> None:
    task = (ROOT / "ansible" / "playbooks" / "tasks" / "ldap-service-account.yml").read_text()
    assert "reject('in', deny_except)" in task
    assert "deny_except | difference(oracle_keys)" in task  # an exception the oracle does not also name fails
