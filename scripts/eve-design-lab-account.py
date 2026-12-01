#!/usr/bin/env python3
"""The EVE-NG account of the separate design-lab project, and a read-only probe of what it can see (ADR 0093).

    .venv/bin/python scripts/eve-design-lab-account.py ensure [--rotate]   (make eve-design-lab-account [ROTATE=1])
    .venv/bin/python scripts/eve-design-lab-account.py probe               (make eve-design-lab-probe)
    .venv/bin/python scripts/eve-design-lab-account.py clip                the password onto the macOS clipboard

ensure: the account in eve/design-lab.yaml exists with its role, its password is the one in production's Vault
(<kv_mount>/data/<vault.path>, {username, password}), and its folder exists. The password is made in memory and written
to Vault first (cas 0, or the current version with --rotate), so EVE-NG never holds a password Vault does not; a rerun
reads it back and finishes what a failed run left. If EVE-NG's API refuses to create the user, the script says how to
create it in the web UI, and the next run sets the Vault password on it. The password is never printed, never in argv
and never in a file.

The role (ADR 0093, amendment 2026-12-01) must be one this EVE-NG's licence offers (eve/design-lab.yaml licence; on
EVE-NG Professional only admin), and it goes through the roles table, never as a bare string. Before writing to EVE-NG,
ensure checks that GET /api/list/roles has the value. It never PUTs a user whose role reads back as a value the table
lacks. After a create or PUT it reads the role back (role_readback): a view that shows anything but account.role gets
the account deleted (a demoting PUT would use the very encoding that just failed), so no other role stays behind. An
account that already reads back right is left as it is.

probe: design-lab's V-06 gate, read only. Logged in as the account (and as admin, to compare), it reads who EVE-NG says
it is, what it sees at the root and in its folder, the host status, and the node lists of the labs it must never
change (eve/design-lab.yaml protected_topologies). Every request passes an allowlist of read endpoints before it is
sent: on EVE-NG a node's start, stop and wipe are GETs too, so "GET only" would not be read only. It never tries to
stop or edit anything. As an admin on EVE-NG Professional the account cannot be scoped, so V-06 (b) is answered
"allowed" without a stop attempt (ADR 0093 amendment). It also prints the licence and any licence or session field
/api/status names, and logs the account out again so it does not keep one of the licence's admin sessions.

clip: for a web-UI login as the account - the password from Vault onto the clipboard, on stdin (never printed).

EVE-NG credentials (admin) from the environment (.env via make): EVE_HOST, EVE_USERNAME, EVE_PASSWORD. Vault: the
owner's administrator token (VAULT_TOKEN, else the make vault-login file).
"""

from __future__ import annotations

import json
import os
import re
import secrets
import ssl
import string
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import requests
import urllib3
import yaml

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

ROOT = Path(__file__).resolve().parent.parent
CONFIG = yaml.safe_load((ROOT / "eve" / "design-lab.yaml").read_text())
ACCOUNT = CONFIG["account"]
LICENCE = CONFIG["licence"]
ROLES = CONFIG["roles"]  # least privilege first
READBACK = tuple(CONFIG["role_readback"])
UNKNOWN = "unknown"
VAULT = yaml.safe_load((ROOT / "itential" / "versions.yaml").read_text())["vault"]
DATA_PATH = f"{VAULT['kv_mount']}/data/{CONFIG['vault']['path']}"
ADMIN_FILE = Path(os.environ.get("VAULT_ADMIN_FILE", Path.home() / ".config/itential-enterprise-lab/vault-admin-token"))
ALPHABET = string.ascii_letters + string.digits

# The only requests the probe may send (path after /api). A node's /start, /stop, /wipe and /export are GETs on EVE-NG,
# and none of them matches: each pattern is anchored at both ends.
SEGMENT = r"[A-Za-z0-9._-]+"
READ_ONLY = (
    re.compile(r"^/auth$"),
    re.compile(r"^/auth/logout$"),  # ends this login's own session; touches no lab
    re.compile(r"^/status$"),
    re.compile(rf"^/folders(?:/{SEGMENT})*/?$"),
    re.compile(rf"^/labs(?:/{SEGMENT})+\.unl$"),
    re.compile(rf"^/labs(?:/{SEGMENT})+\.unl/nodes$"),
    re.compile(r"^/users/[a-z0-9-]+$"),
    re.compile(r"^/list/roles$"),
)


class ReadOnlyViolation(RuntimeError):
    """A request the probe's allowlist does not admit; raised before anything is sent."""


def login_refusal(status: int, body: object, password: str) -> str:
    """EVE-NG's answer to a refused login, for the operator: its HTTP status, code and message, never the password."""
    if not isinstance(body, dict):
        return f"HTTP {status}, non-JSON answer"
    message = str(body.get("message") or "no message")
    if password:
        message = message.replace(password, "***")
    return f"HTTP {status}, code {body.get('code')}: {message}"


class EveApi:
    """A logged-in EVE-NG API session. EVE-NG presents its own certificate, not the lab CA's (docs/manual-steps.md 6c)."""

    refusal = ""  # EVE-NG's answer to this session's last refused login (login_refusal); "" after a success

    def __init__(self, host: str) -> None:
        self.base = f"https://{host}/api"
        self.s = requests.Session()
        self.s.verify = False

    def login(self, user: str, password: str) -> bool:
        r = self.s.post(f"{self.base}/auth/login", json={"username": user, "password": password, "html5": "-1"}, timeout=20)
        try:
            body = r.json()
        except ValueError:
            body = None
        if isinstance(body, dict) and body.get("status") == "success":
            self.refusal = ""
            return True
        self.refusal = login_refusal(r.status_code, body, password)
        return False

    def logout(self) -> None:
        """End this login's session, so it does not hold one of the licence's admin sessions."""
        self.call("GET", "/auth/logout")

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        r = self.s.request(method, f"{self.base}{path}", json=body, timeout=60)
        try:
            return r.json()
        except ValueError:
            return {"status": "error", "code": r.status_code, "message": "non-JSON answer"}


class ReadOnlyEve(EveApi):
    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        if method != "GET" or body is not None or not any(p.match(path) for p in READ_ONLY):
            raise ReadOnlyViolation(f"{method} {path} is not a read the probe may send")
        return super().call(method, path)


# --- Vault ------------------------------------------------------------------------------------------------------------
def vault_token() -> str:
    if os.environ.get("VAULT_TOKEN"):
        return os.environ["VAULT_TOKEN"]
    if ADMIN_FILE.is_file() and ADMIN_FILE.stat().st_size:
        return ADMIN_FILE.read_text().strip()
    sys.exit("no administrator token: run make vault-login first")


def vault_request(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    ctx = ssl.create_default_context(cafile=str(ROOT / "docs" / "lab-root-ca.crt"))
    req = urllib.request.Request(f"{VAULT['prod']['url']}/v1/{path}", method=method,
                                 headers={"X-Vault-Token": vault_token()},
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=30) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, {}


def stored_account() -> tuple[int, dict | None, int]:
    """(HTTP status, {username, password} or None, current version or 0)."""
    status, body = vault_request("GET", DATA_PATH)
    if status != 200:
        return status, None, 0
    data = body.get("data") or {}
    return status, data.get("data"), int((data.get("metadata") or {}).get("version") or 0)


def store_account(password: str, cas: int) -> int:
    body = {"options": {"cas": cas}, "data": {"username": ACCOUNT["username"], "password": password}}
    return vault_request("POST", DATA_PATH, body)[0]


# --- the role (eve/design-lab.yaml: licence, roles, role_readback) ----------------------------------------------------
def role_name(raw: object) -> str:
    """The table's name for a role value EVE-NG answered with; UNKNOWN for a value the table lacks, or for none."""
    if raw is None:
        return UNKNOWN
    return next((r["name"] for r in ROLES if str(r["api"]) == str(raw)), UNKNOWN)


def role_api(name: str) -> object:
    """The value EVE-NG's users API takes for a role, exactly as the table has it (a string or a number)."""
    return next(r["api"] for r in ROLES if r["name"] == name)


def role_label(name: str) -> str:
    return next(r["label"] for r in ROLES if r["name"] == name)


def role_listing(eve: EveApi) -> dict[str, str] | None:
    """GET /api/list/roles as {value: label}; None when EVE-NG does not answer it."""
    body = eve.call("GET", "/list/roles")
    data = body.get("data")
    if body.get("status") != "success" or not isinstance(data, dict):
        return None
    return {str(k): str(v) for k, v in data.items()}


def listing_has_licence_roles(listing: dict[str, str]) -> bool:
    """Every role the licence offers is in EVE-NG's list under the table's value. The list may name more roles than the
    licence grants: on EVE-NG Professional the API took "editor" and stored admin."""
    return all(str(role_api(name)) in listing for name in LICENCE["roles"])


def role_views(admin: EveApi, host: str, password: str) -> tuple[dict[str, object], str]:
    """The account's role as each view in role_readback answers, raw (None where the view cannot be read), and EVE-NG's
    answer when the session view cannot be read ("" when it can).

    session: the account's own GET /api/auth, the role EVE-NG enforces (the login is logged out again, so it does not
    hold one of the licence's admin sessions). admin_view: admin's GET /api/users/<name>.
    """
    name, views, why = ACCOUNT["username"], {}, ""
    for view in READBACK:
        if view != "session":
            body = admin.call("GET", f"/users/{name}")
        else:
            svc = EveApi(host)
            if svc.login(name, password):
                body = svc.call("GET", "/auth")
                svc.logout()
                if body.get("status") != "success":
                    why = f"GET /api/auth as {name} answered {body.get('code')} {body.get('message')}"
            else:
                body, why = {}, f"EVE-NG refused {name}'s login ({svc.refusal})"
        views[view] = (body.get("data") or {}).get("role") if body.get("status") == "success" else None
    return views, why


def shown(views: dict[str, object]) -> str:
    return ", ".join(f"{view} {raw!r} ({role_name(raw)})" for view, raw in views.items())


def sessions_hint() -> str:
    return (f"This EVE-NG {LICENCE['edition']} licence allows {LICENCE['admin_sessions']} concurrent admin sessions, "
            f"and {ACCOUNT['username']} is an admin: if EVE-NG's answer is a session or licence limit, log out of the "
            f"web UI or wait for an eve/build.py run to end, then run again.")


# --- ensure -----------------------------------------------------------------------------------------------------------
def new_password() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(ACCOUNT["password_length"]))


def free_pod(users: dict) -> int:
    low, high = ACCOUNT["pod_range"]
    taken = {int(u.get("pod")) for u in users.values() if str(u.get("pod", "")).lstrip("-").isdigit()}
    for pod in range(low, high + 1):
        if pod not in taken:
            return pod
    raise SystemExit(f"no free EVE-NG POD number in {low}-{high}")


def ensure_folder(admin: EveApi) -> None:
    parent, name = ACCOUNT["folder"].rsplit("/", 1)
    listing = admin.call("GET", f"/folders{parent}/")
    have = {f.get("name") for f in (listing.get("data") or {}).get("folders", [])}
    if name in have:
        return
    made = admin.call("POST", "/folders", {"path": parent or "/", "name": name})
    if made.get("status") != "success":
        raise SystemExit(f"could not create EVE-NG folder {ACCOUNT['folder']}: {made.get('code')} {made.get('message')}")
    print(f"created EVE-NG folder {ACCOUNT['folder']}")


def user_payload(password: str, pod: int) -> dict:
    return {"username": ACCOUNT["username"], "name": ACCOUNT["name"], "email": "", "password": password,
            "role": role_api(ACCOUNT["role"]), "extauth": ACCOUNT["extauth"], "expiration": "-1", "pod": pod,
            "pexpiration": "-1"}


def extauth_ok(user: dict) -> bool:
    """The account's authentication is the configured one (internal), or this EVE-NG does not report it."""
    return user.get("extauth") in (None, ACCOUNT["extauth"])


def manual_create_hint() -> str:
    return (f"EVE-NG's API did not create {ACCOUNT['username']}. Create it once in the web UI as admin (Management -> "
            f"User management -> Add user): username {ACCOUNT['username']}, role {role_label(ACCOUNT['role'])}, any "
            f"temporary password, no expiry; then run make eve-design-lab-account again, which sets the Vault password "
            f"on it and proves the login and the role.")


def encoding_confirmed(admin: EveApi) -> bool:
    """Before a write to EVE-NG: its own list of roles has the value the account's role is sent as."""
    listing = role_listing(admin)
    if listing is None:
        print("EVE-NG did not answer GET /api/list/roles: the read-back alone proves the role")
        return True
    if listing_has_licence_roles(listing):
        return True
    wanted = {str(role_api(name)): role_label(name) for name in LICENCE["roles"]}
    print(f"EVE-NG lists its roles as {listing}, without {wanted} from eve/design-lab.yaml - nothing written to "
          f"EVE-NG. Correct the roles table from that list and the web UI's User management form (ADR 0093).")
    return False


def vault_password(rotate: bool) -> str | None:
    """Vault's password for the account, or a new one written to Vault first (cas), so EVE-NG never holds one Vault
    does not. None (after saying why) when Vault cannot be read or written."""
    status, stored, version = stored_account()
    if status not in (200, 404):
        print(f"Vault answered {status} for {DATA_PATH} (make vault-login?) - nothing done")
        return None
    if stored is not None and not rotate:
        return stored["password"]
    password = new_password()
    written = store_account(password, cas=version)
    if written != 200:
        print(f"Vault answered {written} to the write of {DATA_PATH} (cas {version}) - nothing done in EVE-NG")
        return None
    print(f"the password is in Vault at {DATA_PATH} ({'rotated' if stored else 'new'})")
    return password


def current_user(admin: EveApi) -> dict | None:
    user = admin.call("GET", f"/users/{ACCOUNT['username']}")
    return user.get("data") if user.get("status") == "success" else None


def unmapped_refusal(views: dict[str, object]) -> str | None:
    """Why ensure will not PUT: a role read back as a value the table lacks (the user's actual role is unknown)."""
    unmapped = [view for view, raw in views.items() if raw is not None and role_name(raw) == UNKNOWN]
    if not unmapped:
        return None
    return (f"{ACCOUNT['username']}'s role reads back as {shown(views)}: {' and '.join(unmapped)} not in the roles "
            f"table in eve/design-lab.yaml, so nothing is changed. Check the role in EVE-NG's web UI (Management -> "
            f"User management) and correct the table (ADR 0093).")


def ensure(host: str, admin_user: str, admin_password: str, rotate: bool) -> int:
    if ACCOUNT["role"] not in LICENCE["roles"]:
        print(f"account.role {ACCOUNT['role']} is not a role this EVE-NG {LICENCE['edition']} licence offers "
              f"({LICENCE['roles']}) - nothing done (eve/design-lab.yaml, ADR 0093)")
        return 1
    admin = EveApi(host)
    if not admin.login(admin_user, admin_password):
        print(f"EVE-NG refused the admin login ({admin.refusal}); EVE_USERNAME / EVE_PASSWORD in .env? Nothing done")
        return 1
    password = vault_password(rotate)
    if password is None:
        return 1
    obj = current_user(admin)
    if obj is not None:
        views, _ = role_views(admin, host, password)
        refusal = unmapped_refusal(views)
        if refusal:
            print(refusal)
            return 1
        if not rotate and extauth_ok(obj) and all(role_name(raw) == ACCOUNT["role"] for raw in views.values()):
            ensure_folder(admin)
            return settle(admin, host, password, write_ok=True, created=False)
    if not encoding_confirmed(admin):
        return 1
    ensure_folder(admin)
    answer = write_user(admin, obj, password)
    return settle(admin, host, password, write_ok=answer.get("status") == "success", created=obj is None)


def write_user(admin: EveApi, obj: dict | None, password: str) -> dict:
    """Create the user, or PUT the full object back (EVE-NG Pro edits a user that way, as eve-password.yml does)."""
    name, value = ACCOUNT["username"], role_api(ACCOUNT["role"])
    if obj is None:
        pod = free_pod(admin.call("GET", "/users/").get("data") or {})
        answer = admin.call("POST", "/users", user_payload(password, pod))
        print(f"asked EVE-NG to create {name} with role value {value!r} and authentication {ACCOUNT['extauth']!r}")
    else:
        body = {**obj, "password": password, "role": value, "extauth": ACCOUNT["extauth"]}
        answer = admin.call("PUT", f"/users/{name}", body)
        print(f"asked EVE-NG to set {name}'s password from Vault, role value {value!r} and authentication "
              f"{ACCOUNT['extauth']!r}")
    if answer.get("status") != "success":
        print(f"EVE-NG answered {answer.get('code')} {answer.get('message')} to that request")
    return answer


def settle(admin: EveApi, host: str, password: str, write_ok: bool, created: bool) -> int:
    """Read the role back and fail safe: a role other than account.role never stays behind."""
    name, role = ACCOUNT["username"], ACCOUNT["role"]
    obj = current_user(admin)
    if obj is None:
        print(manual_create_hint() if created else f"{name} is gone from EVE-NG: run make eve-design-lab-account again")
        return 1
    views, why = role_views(admin, host, password)
    if any(raw is not None and role_name(raw) != role for raw in views.values()):
        return remove_account(admin, host, password, views)
    if not extauth_ok(obj):
        print(f"{name} has authentication {obj.get('extauth')!r}, not {ACCOUNT['extauth']!r}: EVE-NG checks its login "
              f"elsewhere, not against the Vault password. Set Authentication to Internal in the web UI (Management -> "
              f"User management -> edit {name}), then run make eve-design-lab-account again (ADR 0093).")
        return 1
    if any(raw is None for raw in views.values()):
        print(f"{name}'s role is not proven: {shown(views)}. {why or 'A view could not be read'}. {sessions_hint()}")
        return 1
    if not write_ok:
        return 1
    print(f"proven: {name} logs in with the password in Vault and reads back as {role} ({shown(views)})")
    print("next: make eve-design-lab-probe (read only); its lines go into design-lab's reports/p0-gate.md")
    return 0


def remove_account(admin: EveApi, host: str, password: str, views: dict[str, object]) -> int:
    """The fail-safe. A PUT to demote would use the very role encoding that just failed, so the account is deleted
    instead; it holds no labs, and its password stays in Vault for the next run."""
    name = ACCOUNT["username"]
    print(f"{name}'s role reads back as {shown(views)}, not {ACCOUNT['role']}. Deleting it rather than leaving it.")
    answer = admin.call("DELETE", f"/users/{name}")
    if current_user(admin) is None:
        print(f"deleted {name}; its password stays in Vault. Correct the roles table (or role_readback) in "
              f"eve/design-lab.yaml from the read-back above and the web UI, then run make eve-design-lab-account again "
              f"(ADR 0093).")
        return 1
    print(f"EVE-NG did not delete {name} ({answer.get('code')} {answer.get('message')}): delete it now in the web UI "
          f"as admin (Management -> User management). Its role is not the one eve/design-lab.yaml sets.")
    return 1


# --- probe ------------------------------------------------------------------------------------------------------------
def protected_labs() -> list[str]:
    return [yaml.safe_load((ROOT / t).read_text())["lab"]["path"] for t in CONFIG["protected_topologies"]]


def node_counts(eve: EveApi, lab: str) -> tuple[bool, int, int]:
    """(readable, nodes, running) as this login sees the lab's node list; status 2 is running on EVE-NG."""
    body = eve.call("GET", f"/labs{lab}/nodes")
    if body.get("status") != "success":
        return False, 0, 0
    data = body.get("data") or {}
    nodes = list(data.values()) if isinstance(data, dict) else list(data)
    return True, len(nodes), sum(1 for n in nodes if n.get("status") == 2)


def probe_report(svc: EveApi, admin: EveApi) -> list[str]:
    who = svc.call("GET", "/auth").get("data") or {}
    root = (svc.call("GET", "/folders/").get("data") or {})
    root_labs = sorted(lab.get("file") or lab.get("name") or "" for lab in root.get("labs", []))
    folder = svc.call("GET", f"/folders{ACCOUNT['folder']}")
    status = svc.call("GET", "/status")
    own = who.get("role")
    admin_view = (admin.call("GET", f"/users/{ACCOUNT['username']}").get("data") or {}).get("role")
    listing = role_listing(admin)
    encoding = "no answer" if listing is None else \
        f"{listing}; {'has' if listing_has_licence_roles(listing) else 'lacks'} the value eve/design-lab.yaml sends"
    fields = {k: v for k, v in (status.get("data") or {}).items() if re.search(r"lic|session|seat", str(k), re.I)}
    lines = [
        f"- account: {who.get('username')!r}, role {who.get('role')!r}, folder {who.get('folder')!r}",
        f"- role: the account's own session (GET /api/auth) says {own!r} ({role_name(own)}); admin's view "
        f"(GET /api/users/{ACCOUNT['username']}) says {admin_view!r} ({role_name(admin_view)})",
        f"- role encoding (GET /api/list/roles): {encoding}",
        f"- licence (eve/design-lab.yaml): EVE-NG {LICENCE['edition']}, roles {LICENCE['roles']}, "
        f"{LICENCE['admin_sessions']} concurrent admin sessions; /api/status licence or session fields: "
        f"{fields or 'none'}",
        f"- root as the account sees it: labs {root_labs}, folders "
        f"{sorted(f.get('name') for f in root.get('folders', []))}",
        f"- its folder {ACCOUNT['folder']}: {'readable' if folder.get('status') == 'success' else 'not readable'}",
        f"- /api/status as the account: {'answers' if status.get('status') == 'success' else 'refused'}, fields "
        f"{sorted((status.get('data') or {}).keys())}",
    ]
    for lab in protected_labs():
        meta = svc.call("GET", f"/labs{lab}")
        readable, nodes, running = node_counts(svc, lab)
        _, _, admin_running = node_counts(admin, lab)
        if admin_running == 0:
            seen = "cannot tell (no node is running as admin)"
        else:
            seen = "visible" if running == admin_running else f"not visible ({running} of {admin_running})"
        lines.append(f"- {lab}: lab {'readable' if meta.get('status') == 'success' else 'not readable'}; node list "
                     f"{'readable' if readable else 'not readable'} ({nodes} nodes); running nodes started by admin: "
                     f"{seen}")
    if ACCOUNT["role"] == "admin":
        lines.append(f"- (b) stop or edit: allowed. The account is an admin, the only role this EVE-NG "
                     f"{LICENCE['edition']} licence offers, so EVE-NG cannot scope it (ADR 0093); design-lab's path "
                     f"guard and its waiver W-5 carry the scoping. Not attempted by this probe.")
    else:
        lines.append("- (b) stop or edit: not attempted by this probe; the owner's check is in ADR 0093")
    return lines


def probe(host: str, admin_user: str, admin_password: str) -> int:
    status, stored, _ = stored_account()
    if status != 200 or not stored:
        print(f"Vault answered {status} for {DATA_PATH}: make eve-design-lab-account first")
        return 1
    svc, admin = ReadOnlyEve(host), ReadOnlyEve(host)
    if not svc.login(ACCOUNT["username"], stored["password"]):
        print(f"EVE-NG refused {ACCOUNT['username']}'s login ({svc.refusal}). {sessions_hint()} If it names the "
              f"password, run make eve-design-lab-account.")
        return 1
    try:
        if not admin.login(admin_user, admin_password):
            print(f"EVE-NG refused the admin login ({admin.refusal}); EVE_USERNAME / EVE_PASSWORD in .env?")
            return 1
        print(f"V-06 probe as {ACCOUNT['username']} (read only, ADR 0093):")
        print("\n".join(probe_report(svc, admin)))
        return 0
    finally:
        svc.logout()


def clip() -> int:
    status, stored, _ = stored_account()
    if status != 200 or not stored:
        print(f"Vault answered {status} for {DATA_PATH}: make eve-design-lab-account first")
        return 1
    subprocess.run(["pbcopy"], input=stored["password"], text=True, check=True)
    print(f"{ACCOUNT['username']}'s password is on the clipboard: paste it into EVE-NG's login, then copy something else")
    return 0


def main(argv: list[str]) -> int:
    if argv not in (["ensure"], ["ensure", "--rotate"], ["probe"], ["clip"]):
        print("usage: eve-design-lab-account.py ensure [--rotate] | probe | clip")
        return 2
    if argv == ["clip"]:
        return clip()
    host, user, password = (os.environ.get(k, "") for k in ("EVE_HOST", "EVE_USERNAME", "EVE_PASSWORD"))
    if not (host and user and password):
        print("EVE_HOST, EVE_USERNAME and EVE_PASSWORD must be set (.env via make)")
        return 2
    if argv[0] == "probe":
        return probe(host, user, password)
    return ensure(host, user, password, rotate=argv[1:] == ["--rotate"])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
