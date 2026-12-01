"""ADR 0093: design-lab's EVE-NG account and the read-only V-06 probe (scripts/eve-design-lab-account.py).

Against a fake EVE-NG and a fake Vault: the password is made in memory, reaches Vault before EVE-NG, is never printed,
and a rerun finishes whatever an earlier run left (Vault without user, user without Vault, a user the web UI made). The
role is the one the licence offers (admin on EVE-NG Professional, the owner's decision of 2026-12-01), goes through the
roles table, and an account whose role reads back as anything else after a write is deleted. The probe sends only
requests its allowlist admits, and the allowlist refuses EVE-NG's mutating GETs (start, stop, wipe) before anything is
sent. No lab access.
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
VAULT_PW = "VaultTestOnly0123456789abcdefABCD"
LAB_PATH = re.compile(r"^/design-lab/dsn-[a-z][a-z0-9]{1,7}\.unl$")  # design-lab spec 05


class FakeEve:
    """Just enough of EVE-NG's API: users, folders, two protected labs with nodes, auth, logout and status."""

    def __init__(self) -> None:
        self.users = {"admin": {"username": "admin", "role": "admin", "pod": 0, "name": "Admin", "extauth": "internal"}}
        self.passwords = {"admin": ADMIN_PW}
        self.folders = {"Shared"}
        self.create_ok = True
        self.labs = {"/enterprise.unl": {1: 2, 2: 2, 3: 0}, "/skills-lab.unl": {1: 0, 2: 0}}
        self.svc_sees_running = False  # EVE-NG Pro: nodes run per user
        # the role encoding: what /api/list/roles answers (None: no answer), how a written role value is stored (the
        # owner's 2026-12-01 run: "editor" in, admin stored), and a hard-coded admin view (EVE-NG's 2016 source)
        self.list_roles: dict | None = {"admin": "Administrator", "editor": "Editor", "user": "User"}
        self.stored_as: dict = {}
        self.admin_view_role: object = None
        self.delete_ok = True
        self.refuse_logins: set[str] = set()  # e.g. the licence's admin sessions are all taken
        self.refusal = {"status": "fail", "code": 401, "message": "Invalid username or password"}
        self.status_data: dict = {"mem": 40, "disk": 60, "version": "6.5.0-27"}
        # per-user authentication (extauth: internal, radius or ad): the owner's EVE-NG made the API's user an external
        # one when the request named none (2026-12-01), and only an internal user logs in with its own password
        self.default_extauth = "radius"
        self.ignore_extauth = False
        self.logins: list[tuple[str, bool]] = []
        self.calls: list[tuple[str, str, str, dict | None]] = []

    def login(self, user: str, password: str) -> bool:
        internal = (self.users.get(user) or {}).get("extauth", "internal") == "internal"
        ok = user not in self.refuse_logins and self.passwords.get(user) == password and internal
        self.logins.append((user, ok))
        return ok

    def _store(self, body: dict, previous: dict | None = None) -> dict:
        user = {k: v for k, v in body.items() if k != "password"}
        user["role"] = self.stored_as.get(body["role"], body["role"])
        if self.ignore_extauth or "extauth" not in body:
            user["extauth"] = (previous or {}).get("extauth", self.default_extauth)
        return user

    def _users(self, method: str, name: str, body: dict | None) -> dict:
        ok = {"status": "success", "code": 200}
        if name not in self.users:
            return {"status": "fail", "code": 404}
        if method == "GET":
            shown = {**self.users[name], **({"role": self.admin_view_role} if self.admin_view_role else {})}
            return {**ok, "data": shown}
        if method == "PUT":
            self.users[name] = self._store(body, self.users[name])
            self.passwords[name] = body["password"]
            return ok
        if method == "DELETE" and self.delete_ok:
            del self.users[name]
            self.passwords.pop(name, None)
            return ok
        return {"status": "fail", "code": 500, "message": "refused"}

    def route(self, who: str, method: str, path: str, body: dict | None) -> dict:
        self.calls.append((who, method, path, body))
        ok = {"status": "success", "code": 200}
        if method == "GET" and path == "/users/":
            return {**ok, "data": dict(self.users)}
        if method == "GET" and path == "/list/roles":
            return {**ok, "data": dict(self.list_roles)} if self.list_roles is not None else {"status": "fail", "code": 404}
        if path.startswith("/users/"):
            return self._users(method, path.rsplit("/", 1)[1], body)
        if method == "POST" and path == "/users":
            if not self.create_ok:
                return {"status": "fail", "code": 400, "message": "not supported"}
            self.users[body["username"]] = self._store(body)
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
        if method == "GET" and path == "/auth/logout":
            return ok
        if method == "GET" and path == "/status":
            return {**ok, "data": dict(self.status_data)}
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
        ok = eve.login(user, password)
        self.refusal = "" if ok else acct.login_refusal(200, eve.refusal, password)
        return ok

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


@pytest.fixture
def role_licence(monkeypatch):
    """A licence that adds Editor and User (Learning Centre or role licences), with the account as an editor."""
    monkeypatch.setitem(acct.LICENCE, "roles", ["admin", "editor", "user"])
    monkeypatch.setitem(acct.ACCOUNT, "role", "editor")


def _ensure(rotate: bool = False) -> int:
    return acct.ensure("eve.test", "admin", ADMIN_PW, rotate=rotate)


def _svc() -> str:
    return acct.ACCOUNT["username"]


def _user_writes(eve: FakeEve) -> list[tuple[str, str]]:
    return [(c[1], c[2]) for c in eve.calls if c[1] in ("POST", "PUT", "DELETE") and c[2].startswith("/users")]


def _existing(eve: FakeEve, role: object, password: str = "temporary", extauth: str | None = "internal") -> None:
    eve.users[_svc()] = {"username": _svc(), "role": role, "pod": 7, "name": "made by hand", "email": ""}
    if extauth is not None:
        eve.users[_svc()]["extauth"] = extauth
    eve.passwords[_svc()] = password


def _stored(vault: FakeVault) -> None:
    vault.data, vault.version = {"username": _svc(), "password": VAULT_PW}, 1


# --- the settings -------------------------------------------------------------------------------------------------------


def test_the_account_settings() -> None:
    a, licence = CONFIG["account"], CONFIG["licence"]
    assert CONFIG["schemaVersion"] == 1
    assert licence == {"edition": "professional", "roles": ["admin"], "admin_sessions": 2}, "the owner's web UI"
    assert a["username"] == "svc-design-lab" and a["role"] == "admin", "the owner's decision: Professional has no other"
    assert a["extauth"] == "internal", "only an internal user logs in with the Vault password"
    assert a["role"] in licence["roles"]
    assert a["folder"] == "/design-lab" and LAB_PATH.match(f"{a['folder']}/dsn-edge01.unl")
    assert a["password_length"] >= 32 and a["pod_range"][0] >= 1
    assert CONFIG["vault"]["path"] == "design-lab/_platform/eve"
    assert acct.DATA_PATH == f"{VAULT['kv_mount']}/data/design-lab/_platform/eve"


def test_the_vault_path_is_the_one_design_labs_policy_reads() -> None:
    dl = VAULT["design_lab"]  # ADR 0092
    assert CONFIG["vault"]["path"] == f"{dl['platform_path']}/eve" and "eve" in dl["platform_entries"]


def test_the_role_table_is_least_privilege_first_and_has_every_licence_role() -> None:
    names = [r["name"] for r in CONFIG["roles"]]
    assert names == ["user", "editor", "admin"], "least privilege first"
    assert len({str(r["api"]) for r in CONFIG["roles"]}) == len(names), "one role per API value"
    assert all(r["label"] for r in CONFIG["roles"])
    assert set(CONFIG["licence"]["roles"]) <= set(names)
    assert CONFIG["role_readback"] and set(CONFIG["role_readback"]) <= {"session", "admin_view"}
    assert "session" in CONFIG["role_readback"], "the role EVE-NG enforces is always read back, and proves the login"


def test_a_role_value_maps_through_the_table_and_anything_else_is_unknown() -> None:
    assert acct.role_name("editor") == "editor" and acct.role_name("admin") == "admin"
    for raw in ("Administrator", "Editor", "1", 1, None, ""):
        assert acct.role_name(raw) == acct.UNKNOWN, raw
    assert acct.role_api("admin") == "admin" and acct.role_label("admin") == "Administrator"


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
    assert user["role"] == "admin" and user["expiration"] == "-1" and user["pod"] == 1
    assert user["extauth"] == "internal", "created internal, not EVE-NG's external default"
    assert eve.passwords[_svc()] == password
    out = capsys.readouterr().out
    assert "proven: svc-design-lab logs in with the password in Vault and reads back as admin" in out
    assert password not in out


@pytest.mark.parametrize("listing", [None, {"admin": "Administrator"}, {"0": "Administrator"}])
def test_the_account_the_owners_run_left_passes_without_being_recreated(lab, capsys, listing) -> None:
    """2026-12-01: svc-design-lab exists as admin with the Vault password; the next run only reads."""
    eve, vault, _ = lab
    _stored(vault)
    _existing(eve, "admin", VAULT_PW)
    eve.folders.add("design-lab")
    eve.admin_view_role, eve.list_roles = "admin", listing
    assert _ensure() == 0
    assert not [c for c in eve.calls if c[1] != "GET"] and not vault.writes, "nothing written anywhere"
    assert eve.users[_svc()]["pod"] == 7 and "proven" in capsys.readouterr().out


def test_a_second_run_changes_nothing(lab) -> None:
    eve, vault, events = lab
    assert _ensure() == 0
    events.clear()
    assert _ensure() == 0
    assert not [e for e in events if e[1] in ("POST", "PUT", "DELETE")], events
    assert len(vault.writes) == 1


def test_a_run_that_stopped_after_vault_finishes_with_the_vault_password(lab) -> None:
    eve, vault, _ = lab
    _stored(vault)
    assert _ensure() == 0
    assert not vault.writes, "an existing password is reused, never replaced"
    assert eve.passwords[_svc()] == VAULT_PW


def test_a_user_the_web_ui_made_gets_the_vault_password_and_the_role(lab) -> None:
    eve, vault, _ = lab
    _existing(eve, "user")
    assert _ensure() == 0
    put = next(c for c in eve.calls if c[1] == "PUT")
    assert put[2] == f"/users/{_svc()}" and put[3]["pod"] == 7 and put[3]["name"] == "made by hand", "full object back"
    assert eve.users[_svc()]["role"] == "admin" and eve.passwords[_svc()] == vault.data["password"]


def test_when_the_api_cannot_create_users_the_owner_is_told_how_and_vault_keeps_the_password(lab, capsys) -> None:
    eve, vault, _ = lab
    eve.create_ok = False
    assert _ensure() == 1
    out = capsys.readouterr().out
    assert "web UI" in out and "role Administrator" in out and vault.data is not None
    assert vault.data["password"] not in out
    _existing(eve, "admin")
    assert _ensure() == 0 and eve.passwords[_svc()] == vault.data["password"]


def test_rotate_writes_a_new_version_on_top_of_the_current_one_and_sets_it(lab) -> None:
    eve, vault, _ = lab
    assert _ensure() == 0
    old = vault.data["password"]
    assert _ensure(rotate=True) == 0
    assert eve.users[_svc()]["extauth"] == "internal", "rotation keeps the account internal"
    assert vault.writes[-1]["options"] == {"cas": 1} and vault.version == 2
    assert vault.data["password"] != old and eve.passwords[_svc()] == vault.data["password"]


def test_a_vault_that_refuses_the_write_leaves_eve_ng_untouched(lab) -> None:
    eve, vault, events = lab
    vault.write_status = 403
    assert _ensure() == 1
    assert not [e for e in events if e[0] == "eve" and e[1] in ("POST", "PUT")]
    assert _svc() not in eve.users


def test_an_account_the_api_made_external_is_put_back_to_internal(lab, capsys) -> None:
    """The owner's run of 2026-12-01: the API made svc-design-lab a RADIUS or AD user, so EVE-NG answered 90014."""
    eve, vault, _ = lab
    _stored(vault)
    _existing(eve, "admin", VAULT_PW, extauth="radius")
    assert _ensure() == 0
    put = next(c for c in eve.calls if c[1] == "PUT")
    assert put[3]["extauth"] == "internal" and eve.users[_svc()]["extauth"] == "internal"
    assert "authentication 'internal'" in capsys.readouterr().out


def test_an_extauth_the_put_does_not_change_is_reported_and_not_deleted(lab, capsys) -> None:
    eve, vault, _ = lab
    _stored(vault)
    _existing(eve, "admin", VAULT_PW, extauth="ad")
    eve.ignore_extauth = True
    assert _ensure() == 1
    out = capsys.readouterr().out
    assert _svc() in eve.users and not [w for w in _user_writes(eve) if w[0] == "DELETE"]
    assert "authentication 'ad', not 'internal'" in out and "Authentication to Internal" in out


def test_an_eve_ng_that_does_not_report_extauth_is_not_put_on_every_run(lab) -> None:
    eve, vault, _ = lab
    _stored(vault)
    _existing(eve, "admin", VAULT_PW, extauth=None)
    eve.folders.add("design-lab")
    assert _ensure() == 0 and not _user_writes(eve)


def test_the_pod_is_the_lowest_free_one() -> None:
    assert acct.free_pod({"admin": {"pod": 0}, "a": {"pod": 1}, "b": {"pod": "2"}, "c": {}}) == 3
    with pytest.raises(SystemExit):
        acct.free_pod({str(i): {"pod": i} for i in range(1, 128)})


def test_a_role_the_licence_does_not_offer_is_refused_before_anything_is_sent(lab, monkeypatch, capsys) -> None:
    _, _, events = lab
    monkeypatch.setitem(acct.ACCOUNT, "role", "editor")
    assert _ensure() == 1
    assert not events and "not a role this EVE-NG professional licence offers (['admin'])" in capsys.readouterr().out


# --- the role and the fail-safe (the owner's run of 2026-12-01: "editor" sent, admin stored) ---------------------------


def test_a_role_list_without_the_accounts_value_stops_a_write_to_eve_ng(lab, capsys) -> None:
    eve, _, _ = lab
    eve.list_roles = {"0": "Administrator", "1": "Editor", "2": "User"}
    assert _ensure() == 1
    out = capsys.readouterr().out
    assert "eve/design-lab.yaml" in out and "'0': 'Administrator'" in out
    assert not [c for c in eve.calls if c[1] != "GET"], "nothing written to EVE-NG"


def test_without_a_role_list_the_read_back_alone_proves_the_role(lab, capsys) -> None:
    eve, _, _ = lab
    eve.list_roles = None
    assert _ensure() == 0 and eve.users[_svc()]["role"] == "admin"
    assert "GET /api/list/roles" in capsys.readouterr().out


@pytest.mark.parametrize("stored", ["user", "editor", "2"])
def test_a_create_that_reads_back_as_another_role_deletes_the_account(lab, capsys, stored: str) -> None:
    eve, vault, _ = lab
    eve.stored_as = {"admin": stored}
    assert _ensure() == 1
    out = capsys.readouterr().out
    assert _svc() not in eve.users and _user_writes(eve) == [("POST", "/users"), ("DELETE", f"/users/{_svc()}")]
    assert f"deleted {_svc()}" in out and vault.data is not None and vault.data["password"] not in out


def test_the_owners_run_with_a_role_licence_deletes_the_admin_it_got(lab, role_licence, capsys) -> None:
    eve, vault, _ = lab
    eve.stored_as = {"editor": "admin"}
    assert _ensure() == 1
    out = capsys.readouterr().out
    assert _svc() not in eve.users, "no admin account stays behind"
    assert _user_writes(eve) == [("POST", "/users"), ("DELETE", f"/users/{_svc()}")]
    assert "'admin'" in out and "created EVE-NG user" not in out, "a create is not reported before its read-back"
    assert vault.data is not None


def test_a_put_that_reads_back_broader_deletes_the_account(lab, role_licence) -> None:
    eve, _, _ = lab
    _existing(eve, "user")
    eve.stored_as = {"editor": "admin"}
    assert _ensure() == 1
    assert [w[0] for w in _user_writes(eve)] == ["PUT", "DELETE"] and _svc() not in eve.users


def test_a_delete_eve_ng_refuses_is_reported_as_an_owner_action(lab, capsys) -> None:
    eve, _, _ = lab
    eve.stored_as, eve.delete_ok = {"admin": "user"}, False
    assert _ensure() == 1
    out = capsys.readouterr().out
    assert "did not delete" in out and "delete it now in the web UI" in out and _svc() in eve.users


@pytest.mark.parametrize("current", ["Administrator", "1", 2, "superuser"])
def test_a_current_role_the_table_does_not_know_is_never_put(lab, capsys, current: object) -> None:
    eve, _, _ = lab
    _existing(eve, current)
    assert _ensure() == 1
    out = capsys.readouterr().out
    assert repr(current) in out and "eve/design-lab.yaml" in out
    assert not _user_writes(eve) and eve.users[_svc()]["role"] == current


def test_a_session_role_the_table_does_not_know_is_never_put(lab, capsys) -> None:
    eve, vault, _ = lab
    _stored(vault)
    _existing(eve, "2", VAULT_PW)
    eve.admin_view_role = "admin"
    assert _ensure() == 1
    assert "session '2'" in capsys.readouterr().out and not _user_writes(eve)


def test_a_hard_coded_admin_view_fails_safe_for_an_editor_until_the_read_back_drops_it(lab, role_licence,
                                                                                        monkeypatch) -> None:
    eve, _, _ = lab
    eve.admin_view_role = "admin"  # EVE-NG's 2016 source: admin's GET /api/users/<name> says admin for everyone
    assert _ensure() == 1 and _svc() not in eve.users
    monkeypatch.setattr(acct, "READBACK", ("session",))
    assert _ensure() == 0 and eve.users[_svc()]["role"] == "editor"


def test_a_corrected_table_is_all_a_different_encoding_needs(lab, monkeypatch) -> None:
    eve, _, _ = lab
    eve.list_roles = {"0": "Administrator", "1": "Editor", "2": "User"}
    monkeypatch.setattr(acct, "ROLES", [{"name": "user", "api": 2, "label": "User"},
                                        {"name": "editor", "api": 1, "label": "Editor"},
                                        {"name": "admin", "api": 0, "label": "Administrator"}])
    assert _ensure() == 0
    post = next(c for c in eve.calls if c[1] == "POST" and c[2] == "/users")
    assert eve.users[_svc()]["role"] == 0 and post[3]["role"] == 0


def test_a_refused_account_login_is_not_proven_and_not_deleted(lab, capsys) -> None:
    """A third admin session may be refused by the licence: that is not a wrong role. EVE-NG's own answer is shown."""
    eve, vault, _ = lab
    eve.refuse_logins = {_svc()}
    eve.refusal = {"status": "fail", "code": 403, "message": "Maximum number of admin sessions reached"}
    assert _ensure() == 1
    out = capsys.readouterr().out
    assert _svc() in eve.users and not [w for w in _user_writes(eve) if w[0] == "DELETE"]
    assert "not proven" in out and "2 concurrent admin sessions" in out
    assert f"EVE-NG refused {_svc()}'s login (HTTP 200, code 403: Maximum number of admin sessions reached)" in out
    assert vault.data["password"] not in out


def test_an_unreadable_auth_answer_is_named(lab, monkeypatch, capsys) -> None:
    eve, _, _ = lab
    route = eve.route

    def no_auth(who, method, path, body):
        if who == _svc() and path == "/auth":
            eve.calls.append((who, method, path, body))
            return {"status": "fail", "code": 412, "message": "session expired"}
        return route(who, method, path, body)

    monkeypatch.setattr(eve, "route", no_auth)
    assert _ensure() == 1
    assert f"GET /api/auth as {_svc()} answered 412 session expired" in capsys.readouterr().out


def test_a_login_refusal_shows_eve_ngs_answer_and_never_the_password() -> None:
    body = {"status": "fail", "code": 403, "message": "Licensed admin sessions exceeded (90044)"}
    assert acct.login_refusal(403, body, "pw-1") == "HTTP 403, code 403: Licensed admin sessions exceeded (90044)"
    echoed = {"status": "fail", "code": 400, "message": "bad password pw-SECRET-1 for svc-design-lab"}
    assert acct.login_refusal(400, echoed, "pw-SECRET-1") == "HTTP 400, code 400: bad password *** for svc-design-lab"
    assert acct.login_refusal(502, None, "pw-1") == "HTTP 502, non-JSON answer"
    assert acct.login_refusal(200, {"status": "fail"}, "") == "HTTP 200, code None: no message"


def test_the_real_login_keeps_eve_ngs_answer() -> None:
    class Answer:
        def __init__(self, status: int, body: object) -> None:
            self.status_code, self._body = status, body

        def json(self) -> object:
            if self._body is None:
                raise ValueError("not JSON")
            return self._body

    class Session:
        def __init__(self, answer: Answer) -> None:
            self.answer, self.sent = answer, []

        def post(self, url, json, timeout):
            self.sent.append((url, json))
            return self.answer

    api = acct.EveApi("eve.test")
    api.s = Session(Answer(403, {"status": "fail", "code": 403, "message": "too many sessions"}))
    assert not api.login("svc-design-lab", "pw-1") and api.refusal == "HTTP 403, code 403: too many sessions"
    api.s = Session(Answer(502, None))
    assert not api.login("svc-design-lab", "pw-1") and api.refusal == "HTTP 502, non-JSON answer"
    api.s = Session(Answer(200, {"status": "success", "code": 200}))
    assert api.login("svc-design-lab", "pw-1") and api.refusal == ""


def test_every_account_login_is_logged_out_again(lab) -> None:
    eve, _, _ = lab
    assert _ensure() == 0
    logins = sum(1 for user, ok in eve.logins if user == _svc() and ok)
    logouts = sum(1 for c in eve.calls if c[0] == _svc() and c[2] == "/auth/logout")
    assert logins and logins == logouts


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
    ("DELETE", "/users/svc-design-lab"),
    ("GET", "/users/"),
    ("GET", "/list/roles/admin"),
    ("POST", "/auth/logout"),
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
    assert eve.calls[-1][:3] == (_svc(), "GET", "/auth/logout"), "the account's session is ended"
    assert "/enterprise.unl: lab readable; node list readable (3 nodes); running nodes started by admin: " \
           "not visible (0 of 2)" in out
    assert "/skills-lab.unl" in out and "cannot tell (no node is running as admin)" in out
    assert "own session (GET /api/auth) says 'admin' (admin); admin's view (GET /api/users/svc-design-lab) says " \
           "'admin' (admin)" in out
    assert "role encoding (GET /api/list/roles): {'admin': 'Administrator', 'editor': 'Editor', 'user': 'User'}; " \
           "has the value eve/design-lab.yaml sends" in out
    assert "licence (eve/design-lab.yaml): EVE-NG professional, roles ['admin'], 2 concurrent admin sessions; " \
           "/api/status licence or session fields: none" in out
    assert "(b) stop or edit: allowed. The account is an admin, the only role this EVE-NG professional licence " \
           "offers, so EVE-NG cannot scope it" in out
    assert eve.passwords[_svc()] not in out and ADMIN_PW not in out


def test_the_probe_prints_licence_fields_status_names(lab, capsys) -> None:
    eve, _, _ = lab
    assert _ensure() == 0
    eve.status_data = {**eve.status_data, "licensed_admin_sessions": 2, "active_sessions": 3}
    assert acct.probe("eve.test", "admin", ADMIN_PW) == 0
    assert "/api/status licence or session fields: {'licensed_admin_sessions': 2, 'active_sessions': 3}" \
           in capsys.readouterr().out


def test_the_probe_shows_a_role_the_two_views_disagree_on(lab, capsys) -> None:
    eve, _, _ = lab
    assert _ensure() == 0
    eve.admin_view_role, eve.list_roles = "user", {"1": "Editor"}
    assert acct.probe("eve.test", "admin", ADMIN_PW) == 0
    out = capsys.readouterr().out
    assert "says 'admin' (admin); admin's view (GET /api/users/svc-design-lab) says 'user' (user)" in out
    assert "lacks the value eve/design-lab.yaml sends" in out


def test_with_a_role_licence_the_stop_check_is_the_owners_again(lab, role_licence, capsys) -> None:
    assert _ensure() == 0
    assert acct.probe("eve.test", "admin", ADMIN_PW) == 0
    assert "(b) stop or edit: not attempted by this probe; the owner's check is in ADR 0093" in capsys.readouterr().out


def test_the_probe_reports_running_nodes_it_can_see(lab, capsys) -> None:
    eve, _, _ = lab
    assert _ensure() == 0
    eve.svc_sees_running = True
    assert acct.probe("eve.test", "admin", ADMIN_PW) == 0
    assert "running nodes started by admin: visible" in capsys.readouterr().out


def test_the_probe_needs_the_account_first(lab, capsys) -> None:
    assert acct.probe("eve.test", "admin", ADMIN_PW) == 1
    assert "make eve-design-lab-account first" in capsys.readouterr().out


def test_a_refused_probe_login_names_the_session_limit(lab, capsys) -> None:
    eve, _, _ = lab
    assert _ensure() == 0
    eve.refuse_logins = {_svc()}
    assert acct.probe("eve.test", "admin", ADMIN_PW) == 1
    out = capsys.readouterr().out
    assert "2 concurrent admin sessions" in out
    assert f"EVE-NG refused {_svc()}'s login (HTTP 200, code 401: Invalid username or password)" in out


def test_a_refused_admin_login_shows_eve_ngs_answer(lab, capsys) -> None:
    eve, _, _ = lab
    eve.refuse_logins = {"admin"}
    assert _ensure() == 1
    out = capsys.readouterr().out
    assert "EVE-NG refused the admin login (HTTP 200, code 401: Invalid username or password)" in out
    assert ADMIN_PW not in out


# --- wiring -----------------------------------------------------------------------------------------------------------


def test_make_runs_both_with_the_env_and_the_adr_records_the_decision() -> None:
    make = (ROOT / "Makefile").read_text()
    assert re.search(r"^eve-design-lab-account: ## .*\n\t\$\(load_env\) \.venv/bin/python scripts/eve-design-lab-account\.py "
                     r"ensure \$\(if \$\(ROTATE\),--rotate,\)$", make, re.M)
    assert re.search(r"^eve-design-lab-probe: ## .*\n\t\$\(load_env\) \.venv/bin/python scripts/eve-design-lab-account\.py "
                     r"probe$", make, re.M)
    adr = next((ROOT / "docs" / "adr").glob("0093-*.md")).read_text()
    assert re.search(r"^# 0093 — ", adr, re.M) and "V-06" in adr and "/enterprise.unl" in adr
    assert "never" in adr.lower() and "skills-lab" in adr
    amendment = adr[adr.index("## Amendment 2026-12-01"):]
    assert "Keep it as admin" in amendment and "W-5" in amendment and "2 concurrent admin sessions" in amendment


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
