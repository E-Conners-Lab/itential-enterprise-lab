"""ADR 0093: design-lab's EVE-NG account and the read-only V-06 probe (scripts/eve-design-lab-account.py).

Against a fake EVE-NG and a fake Vault: the password is made in memory, reaches Vault before EVE-NG, is never printed,
and a rerun finishes whatever an earlier run left (Vault without user, user without Vault, a user the web UI made). The
probe sends only requests its allowlist admits, and the allowlist refuses EVE-NG's mutating GETs (start, stop, wipe)
before anything is sent. No lab access.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("eve_design_lab_account", ROOT / "scripts" / "eve-design-lab-account.py")
acct = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(acct)
CONFIG = yaml.safe_load((ROOT / "eve" / "design-lab.yaml").read_text())
VAULT = yaml.safe_load((ROOT / "itential" / "versions.yaml").read_text())["vault"]
ADMIN_PW = "AdminTestOnly"
LAB_PATH = re.compile(r"^/design-lab/dsn-[a-z][a-z0-9]{1,7}\.unl$")  # design-lab spec 05


class FakeEve:
    """Just enough of EVE-NG's API: users, folders, two protected labs with nodes, auth and status."""

    def __init__(self) -> None:
        self.users = {"admin": {"username": "admin", "role": "admin", "pod": 0, "name": "Admin"}}
        self.passwords = {"admin": ADMIN_PW}
        self.folders = {"Shared"}
        self.create_ok = True
        self.labs = {"/enterprise.unl": {1: 2, 2: 2, 3: 0}, "/skills-lab.unl": {1: 0, 2: 0}}
        self.svc_sees_running = False  # EVE-NG Pro: nodes run per user
        self.calls: list[tuple[str, str, str, dict | None]] = []

    def route(self, who: str, method: str, path: str, body: dict | None) -> dict:
        self.calls.append((who, method, path, body))
        ok = {"status": "success", "code": 200}
        svc = acct.ACCOUNT["username"]
        if method == "GET" and path == "/users/":
            return {**ok, "data": dict(self.users)}
        if path.startswith("/users/"):
            name = path.rsplit("/", 1)[1]
            if method == "GET":
                return {**ok, "data": dict(self.users[name])} if name in self.users else {"status": "fail", "code": 404}
            if method == "PUT" and name in self.users:
                self.users[name] = {k: v for k, v in body.items() if k != "password"}
                self.passwords[name] = body["password"]
                return ok
        if method == "POST" and path == "/users":
            if not self.create_ok:
                return {"status": "fail", "code": 400, "message": "not supported"}
            self.users[body["username"]] = {k: v for k, v in body.items() if k != "password"}
            self.passwords[body["username"]] = body["password"]
            return {**ok, "code": 201}
        if method == "GET" and path == "/folders/":
            labs = [{"file": p.lstrip("/"), "path": p} for p in self.labs]
            return {**ok, "data": {"folders": [{"name": f} for f in sorted(self.folders)], "labs": labs}}
        if method == "GET" and path.startswith("/folders/"):
            return ok if path.rsplit("/", 1)[1] in self.folders else {"status": "fail", "code": 404}
        if method == "POST" and path == "/folders":
            self.folders.add(body["name"])
            return ok
        if method == "GET" and path == "/auth":
            return {**ok, "data": {"username": who, "role": self.users[who]["role"], "folder": "/"}}
        if method == "GET" and path == "/status":
            return {**ok, "data": {"mem": 40, "disk": 60, "version": "6.5.0-27"}}
        for lab, nodes in self.labs.items():
            if method == "GET" and path == f"/labs{lab}":
                return {**ok, "data": {"name": lab}}
            if method == "GET" and path == f"/labs{lab}/nodes":
                running = who == "admin" or self.svc_sees_running
                return {**ok, "data": {str(i): {"id": i, "status": s if running else 0} for i, s in nodes.items()}}
        raise AssertionError(f"unexpected {method} {path}")


class FakeVault:
    def __init__(self) -> None:
        self.data: dict | None = None
        self.version = 0
        self.write_status = 200
        self.writes: list[dict] = []

    def request(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        assert path == acct.DATA_PATH, path
        if method == "GET":
            if self.data is None:
                return 404, {}
            return 200, {"data": {"data": dict(self.data), "metadata": {"version": self.version}}}
        assert method == "POST"
        self.writes.append(body)
        if self.write_status != 200 or body["options"]["cas"] != self.version:
            return self.write_status if self.write_status != 200 else 400, {}
        self.data, self.version = dict(body["data"]), self.version + 1
        return 200, {}


@pytest.fixture
def lab(monkeypatch):
    eve, vault, events = FakeEve(), FakeVault(), []

    def login(self, user, password):
        self._who = user
        return eve.passwords.get(user) == password

    def call(self, method, path, body=None):
        events.append(("eve", method, path))
        return eve.route(self._who, method, path, body)

    def vreq(method, path, body=None):
        events.append(("vault", method, path))
        return vault.request(method, path, body)

    monkeypatch.setattr(acct.EveApi, "login", login)
    monkeypatch.setattr(acct.EveApi, "call", call)
    monkeypatch.setattr(acct, "vault_request", vreq)
    return eve, vault, events


def _ensure(rotate: bool = False) -> int:
    return acct.ensure("eve.test", "admin", ADMIN_PW, rotate=rotate)


def _svc() -> str:
    return acct.ACCOUNT["username"]


# --- the settings -------------------------------------------------------------------------------------------------------


def test_the_account_settings() -> None:
    a = CONFIG["account"]
    assert CONFIG["schemaVersion"] == 1
    assert a["username"] == "svc-design-lab" and a["role"] == "editor", "the least EVE-NG Pro role that creates labs"
    assert a["folder"] == "/design-lab" and LAB_PATH.match(f"{a['folder']}/dsn-edge01.unl")
    assert a["password_length"] >= 32 and a["pod_range"][0] >= 1
    assert CONFIG["vault"]["path"] == "design-lab/_platform/eve"
    assert acct.DATA_PATH == f"{VAULT['kv_mount']}/data/design-lab/_platform/eve"


def test_the_vault_path_is_the_one_design_labs_policy_reads() -> None:
    """ADR 0092 (its own PR) lays out vault.design_lab; once both are in, the account's entry is its platform branch."""
    dl = VAULT.get("design_lab")
    if dl is None:
        pytest.skip("vault.design_lab (ADR 0092) is not on this branch")
    assert CONFIG["vault"]["path"] == f"{dl['platform_path']}/eve" and "eve" in dl["platform_entries"]


def test_the_protected_labs_are_the_enterprise_and_skills_labs() -> None:
    assert acct.protected_labs() == ["/enterprise.unl", "/skills-lab.unl"]
    for lab in acct.protected_labs():
        assert not LAB_PATH.match(lab), f"{lab} would pass design-lab's own path guard"


# --- ensure ---------------------------------------------------------------------------------------------------------


def test_a_fresh_run_writes_vault_first_then_makes_the_folder_and_the_user(lab, capsys) -> None:
    eve, vault, events = lab
    assert _ensure() == 0
    password = vault.data["password"]
    assert len(password) == 32 and password.isalnum() and vault.data["username"] == _svc()
    assert vault.writes[0]["options"] == {"cas": 0}
    first_write = events.index(("vault", "POST", acct.DATA_PATH))
    first_eve_write = next(i for i, e in enumerate(events) if e[0] == "eve" and e[1] in ("POST", "PUT"))
    assert first_write < first_eve_write, "Vault holds the password before EVE-NG does"
    assert "design-lab" in eve.folders
    user = eve.users[_svc()]
    assert user["role"] == "editor" and user["expiration"] == "-1" and user["pod"] == 1
    assert eve.passwords[_svc()] == password
    assert password not in capsys.readouterr().out


def test_a_second_run_changes_nothing(lab) -> None:
    eve, vault, events = lab
    assert _ensure() == 0
    events.clear()
    assert _ensure() == 0
    assert not [e for e in events if e[1] in ("POST", "PUT")], events
    assert len(vault.writes) == 1


def test_a_run_that_stopped_after_vault_finishes_with_the_vault_password(lab) -> None:
    eve, vault, _ = lab
    vault.data, vault.version = {"username": _svc(), "password": "VaultTestOnly0123456789abcdefABCD"}, 1
    assert _ensure() == 0
    assert not vault.writes, "an existing password is reused, never replaced"
    assert eve.passwords[_svc()] == "VaultTestOnly0123456789abcdefABCD"


def test_a_user_the_web_ui_made_gets_the_vault_password_and_the_role(lab) -> None:
    eve, vault, _ = lab
    eve.users[_svc()] = {"username": _svc(), "role": "user", "pod": 7, "name": "made by hand", "email": ""}
    eve.passwords[_svc()] = "temporary"
    assert _ensure() == 0
    put = next(c for c in eve.calls if c[1] == "PUT")
    assert put[2] == f"/users/{_svc()}" and put[3]["pod"] == 7 and put[3]["name"] == "made by hand", "full object back"
    assert eve.users[_svc()]["role"] == "editor" and eve.passwords[_svc()] == vault.data["password"]


def test_when_the_api_cannot_create_users_the_owner_is_told_how_and_vault_keeps_the_password(lab, capsys) -> None:
    eve, vault, _ = lab
    eve.create_ok = False
    assert _ensure() == 1
    out = capsys.readouterr().out
    assert "web UI" in out and "role Editor" in out and vault.data is not None
    assert vault.data["password"] not in out
    eve.users[_svc()] = {"username": _svc(), "role": "editor", "pod": 2, "name": "made by hand"}
    eve.passwords[_svc()] = "temporary"
    assert _ensure() == 0 and eve.passwords[_svc()] == vault.data["password"]


def test_rotate_writes_a_new_version_on_top_of_the_current_one_and_sets_it(lab) -> None:
    eve, vault, _ = lab
    assert _ensure() == 0
    old = vault.data["password"]
    assert _ensure(rotate=True) == 0
    assert vault.writes[-1]["options"] == {"cas": 1} and vault.version == 2
    assert vault.data["password"] != old and eve.passwords[_svc()] == vault.data["password"]


def test_a_vault_that_refuses_the_write_leaves_eve_ng_untouched(lab) -> None:
    eve, vault, events = lab
    vault.write_status = 403
    assert _ensure() == 1
    assert not [e for e in events if e[0] == "eve" and e[1] in ("POST", "PUT")]
    assert _svc() not in eve.users


def test_the_pod_is_the_lowest_free_one() -> None:
    assert acct.free_pod({"admin": {"pod": 0}, "a": {"pod": 1}, "b": {"pod": "2"}, "c": {}}) == 3
    with pytest.raises(SystemExit):
        acct.free_pod({str(i): {"pod": i} for i in range(1, 128)})


# --- probe ------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("method,path", [
    ("GET", "/labs/enterprise.unl/nodes/1/stop/stopmode=3"),
    ("GET", "/labs/enterprise.unl/nodes/stop"),
    ("GET", "/labs/skills-lab.unl/nodes/1/start"),
    ("GET", "/labs/skills-lab.unl/nodes/1/wipe"),
    ("GET", "/labs/enterprise.unl/nodes/1/export"),
    ("GET", "/labs/enterprise.unl/nodes/1"),
    ("GET", "/labs/enterprise.unl/../enterprise.unl/nodes/stop"),
    ("PUT", "/labs/enterprise.unl"),
    ("PUT", "/labs/skills-lab.unl/nodes/1"),
    ("DELETE", "/labs/skills-lab.unl"),
    ("POST", "/labs"),
    ("PUT", "/users/svc-design-lab"),
    ("GET", "/users/"),
])
def test_the_probe_refuses_anything_but_its_reads_before_sending(lab, method: str, path: str) -> None:
    eve, _, events = lab
    probe = acct.ReadOnlyEve("eve.test")
    probe.login("admin", ADMIN_PW)
    with pytest.raises(acct.ReadOnlyViolation):
        probe.call(method, path)
    assert not events, "nothing was sent"


def test_the_probe_only_reads_and_reports_what_the_account_sees(lab, capsys) -> None:
    eve, _, _ = lab
    assert _ensure() == 0
    eve.calls.clear()
    assert acct.probe("eve.test", "admin", ADMIN_PW) == 0
    out = capsys.readouterr().out
    for who, method, path, body in eve.calls:
        assert method == "GET" and body is None and any(p.match(path) for p in acct.READ_ONLY), (who, method, path)
    assert "/enterprise.unl: lab readable; node list readable (3 nodes); running nodes started by admin: " \
           "not visible (0 of 2)" in out
    assert "/skills-lab.unl" in out and "cannot tell (no node is running as admin)" in out
    assert "(b) stop or edit: not attempted by this probe" in out
    assert eve.passwords[_svc()] not in out and ADMIN_PW not in out


def test_the_probe_reports_running_nodes_it_can_see(lab, capsys) -> None:
    eve, _, _ = lab
    assert _ensure() == 0
    eve.svc_sees_running = True
    assert acct.probe("eve.test", "admin", ADMIN_PW) == 0
    assert "running nodes started by admin: visible" in capsys.readouterr().out


def test_the_probe_needs_the_account_first(lab, capsys) -> None:
    assert acct.probe("eve.test", "admin", ADMIN_PW) == 1
    assert "make eve-design-lab-account first" in capsys.readouterr().out


# --- wiring -----------------------------------------------------------------------------------------------------------


def test_make_runs_both_with_the_env_and_the_adr_records_the_owner_check() -> None:
    make = (ROOT / "Makefile").read_text()
    assert re.search(r"^eve-design-lab-account: ## .*\n\t\$\(load_env\) \.venv/bin/python scripts/eve-design-lab-account\.py "
                     r"ensure \$\(if \$\(ROTATE\),--rotate,\)$", make, re.M)
    assert re.search(r"^eve-design-lab-probe: ## .*\n\t\$\(load_env\) \.venv/bin/python scripts/eve-design-lab-account\.py "
                     r"probe$", make, re.M)
    adr = next((ROOT / "docs" / "adr").glob("0093-*.md")).read_text()
    assert re.search(r"^# 0093 — ", adr, re.M) and "V-06" in adr and "/enterprise.unl" in adr
    assert "never" in adr.lower() and "skills-lab" in adr


def test_clip_puts_the_password_on_the_clipboard_on_stdin_and_never_prints_it(lab, monkeypatch, capsys) -> None:
    _, vault, _ = lab
    assert _ensure() == 0
    seen = {}

    def run(cmd, **kw):
        seen.update(cmd=cmd, **kw)

    monkeypatch.setattr(acct.subprocess, "run", run)
    assert acct.main(["clip"]) == 0
    assert seen["cmd"] == ["pbcopy"] and seen["input"] == vault.data["password"]
    assert vault.data["password"] not in capsys.readouterr().out
