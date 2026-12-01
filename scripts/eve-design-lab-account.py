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

The role goes through eve/design-lab.yaml's roles table (ADR 0093, amendment 2026-12-01), never as a bare string.
Before writing anything, ensure compares the table with EVE-NG's GET /api/list/roles. It never PUTs a user whose role
reads back as a value the table lacks. After every create or PUT it reads the role back (role_readback); if any view
shows a role broader than the account's, or an unknown one, it deletes the account (a demoting PUT would use the very
encoding that just failed) and exits non-zero, so no broader role stays behind.

probe: design-lab's V-06 gate, read only. Logged in as the account (and as admin, to compare), it reads who EVE-NG says
it is, what it sees at the root and in its folder, the host status, and the node lists of the labs it must never
change (eve/design-lab.yaml protected_topologies). Every request passes an allowlist of read endpoints before it is
sent: on EVE-NG a node's start, stop and wipe are GETs too, so "GET only" would not be read only. It never tries to
stop or edit anything; that half of V-06 is an owner step (ADR 0093).

clip: for that owner step's web-UI login only - the password from Vault onto the clipboard, on stdin (never printed).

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
    re.compile(r"^/status$"),
    re.compile(rf"^/folders(?:/{SEGMENT})*/?$"),
    re.compile(rf"^/labs(?:/{SEGMENT})+\.unl$"),
    re.compile(rf"^/labs(?:/{SEGMENT})+\.unl/nodes$"),
    re.compile(r"^/users/[a-z0-9-]+$"),
    re.compile(r"^/list/roles$"),
)


class ReadOnlyViolation(RuntimeError):
    """A request the probe's allowlist does not admit; raised before anything is sent."""


class EveApi:
    """A logged-in EVE-NG API session. EVE-NG presents its own certificate, not the lab CA's (docs/manual-steps.md 6c)."""

    def __init__(self, host: str) -> None:
        self.base = f"https://{host}/api"
        self.s = requests.Session()
        self.s.verify = False

    def login(self, user: str, password: str) -> bool:
        r = self.s.post(f"{self.base}/auth/login", json={"username": user, "password": password, "html5": "-1"}, timeout=20)
        try:
            return r.json().get("status") == "success"
        except ValueError:
            return False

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


# --- the role encoding (eve/design-lab.yaml roles: the one place to correct it) --------------------------------------
def role_name(raw: object) -> str:
    """The table's name for a role value EVE-NG answered with; UNKNOWN for a value the table lacks, or for none."""
    if raw is None:
        return UNKNOWN
    return next((r["name"] for r in ROLES if str(r["api"]) == str(raw)), UNKNOWN)


def broader(name: str) -> bool:
    """Broader than the account's role. UNKNOWN ranks above every row: an unknown role is treated as admin."""
    rank = [r["name"] for r in ROLES]
    return (rank.index(name) if name in rank else len(rank)) > rank.index(ACCOUNT["role"])


def role_api(name: str) -> object:
    """The value EVE-NG's users API takes for a role, exactly as the table has it (a string or a number)."""
    return next(r["api"] for r in ROLES if r["name"] == name)


def role_listing(eve: EveApi) -> dict[str, str] | None:
    """GET /api/list/roles as {value: label}; None when EVE-NG does not answer it."""
    body = eve.call("GET", "/list/roles")
    data = body.get("data")
    if body.get("status") != "success" or not isinstance(data, dict):
        return None
    return {str(k): str(v) for k, v in data.items()}


def table_matches(listing: dict[str, str]) -> bool:
    return all(listing.get(str(r["api"]), "").lower() == str(r["label"]).lower() for r in ROLES)


def role_views(admin: EveApi, host: str, password: str) -> dict[str, object]:
    """The account's role as each view in role_readback answers, raw; None where the view cannot be read.

    session: the account's own GET /api/auth, the role EVE-NG enforces. admin_view: admin's GET /api/users/<name>.
    """
    views: dict[str, object] = {}
    for view in READBACK:
        if view == "session":
            svc = EveApi(host)
            body = svc.call("GET", "/auth") if svc.login(ACCOUNT["username"], password) else {}
        else:
            body = admin.call("GET", f"/users/{ACCOUNT['username']}")
        views[view] = (body.get("data") or {}).get("role") if body.get("status") == "success" else None
    return views


def shown(views: dict[str, object]) -> str:
    return ", ".join(f"{view} {raw!r} ({role_name(raw)})" for view, raw in views.items())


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
            "role": role_api(ACCOUNT["role"]), "expiration": "-1", "pod": pod, "pexpiration": "-1"}


def manual_create_hint() -> str:
    label = next(r["label"] for r in ROLES if r["name"] == ACCOUNT["role"])
    return (f"EVE-NG's API did not create {ACCOUNT['username']}. Create it once in the web UI as admin (Management -> "
            f"User management -> Add user): username {ACCOUNT['username']}, role {label}, any temporary password, no "
            f"expiry; then run make eve-design-lab-account again, which sets the Vault password on it and proves the "
            f"login and the role.")


def encoding_confirmed(admin: EveApi) -> bool:
    """The roles table against EVE-NG's own list, before anything is written anywhere."""
    listing = role_listing(admin)
    if listing is None:
        print("EVE-NG did not answer GET /api/list/roles: the read-back alone proves the role")
        return True
    if table_matches(listing):
        return True
    table = {str(r["api"]): r["label"] for r in ROLES}
    print(f"EVE-NG lists its roles as {listing}; the roles table in eve/design-lab.yaml has {table} - nothing written. "
          f"Correct the table from that list and the web UI's User management form (ADR 0093), then run again.")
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


def ensure(host: str, admin_user: str, admin_password: str, rotate: bool) -> int:
    admin = EveApi(host)
    if not admin.login(admin_user, admin_password):
        print("EVE-NG refused the admin login (EVE_USERNAME / EVE_PASSWORD in .env) - nothing done")
        return 1
    if not encoding_confirmed(admin):
        return 1
    password = vault_password(rotate)
    if password is None:
        return 1
    ensure_folder(admin)
    name, value = ACCOUNT["username"], role_api(ACCOUNT["role"])
    obj = current_user(admin)
    if obj is None:
        pod = free_pod(admin.call("GET", "/users/").get("data") or {})
        answer = admin.call("POST", "/users", user_payload(password, pod))
        print(f"asked EVE-NG to create {name} with role value {value!r}")
    else:
        views = role_views(admin, host, password)
        unmapped = [view for view, raw in views.items() if raw is not None and role_name(raw) == UNKNOWN]
        if unmapped:
            print(f"{name}'s role reads back as {shown(views)}: {' and '.join(unmapped)} not in the roles table in "
                  f"eve/design-lab.yaml, so nothing is changed. Check the role in EVE-NG's web UI (Management -> User "
                  f"management) and correct the table (ADR 0093).")
            return 1
        if not rotate and all(role_name(raw) == ACCOUNT["role"] for raw in views.values()):
            return settle(admin, host, password, write_ok=True, created=False)
        # EVE-NG Pro edits a user with the full object (as eve-password.yml does)
        answer = admin.call("PUT", f"/users/{name}", {**obj, "password": password, "role": value})
        print(f"asked EVE-NG to set {name}'s password from Vault and role value {value!r}")
    if answer.get("status") != "success":
        print(f"EVE-NG answered {answer.get('code')} {answer.get('message')} to that request")
    return settle(admin, host, password, write_ok=answer.get("status") == "success", created=obj is None)


def settle(admin: EveApi, host: str, password: str, write_ok: bool, created: bool) -> int:
    """Read the role back and fail safe: a role broader than intended, or unknown, never stays behind."""
    name, role = ACCOUNT["username"], ACCOUNT["role"]
    if current_user(admin) is None:
        print(manual_create_hint() if created else f"{name} is gone from EVE-NG: run make eve-design-lab-account again")
        return 1
    views = role_views(admin, host, password)
    names = [role_name(raw) for raw in views.values()]
    if any(broader(n) for n in names):
        return remove_account(admin, host, password, views)
    if any(n != role for n in names):
        print(f"{name}'s role reads back as {shown(views)}, not {role}. Narrower, so it stays; correct the roles table "
              f"in eve/design-lab.yaml if it names the wrong value (ADR 0093)")
        return 1
    if not write_ok:
        return 1
    if not EveApi(host).login(name, password):
        print(f"{name} cannot log in with the Vault password")
        return 1
    print(f"proven: {name} logs in with the password in Vault and reads back as {role} ({shown(views)})")
    print("next: make eve-design-lab-probe (read only), then the owner's V-06 check in ADR 0093")
    return 0


def remove_account(admin: EveApi, host: str, password: str, views: dict[str, object]) -> int:
    """The fail-safe. A PUT to demote would use the very role encoding that just failed, so the account is deleted
    instead; it holds no labs, and its password stays in Vault for the next run."""
    name = ACCOUNT["username"]
    print(f"{name}'s role reads back as {shown(views)}: broader than {ACCOUNT['role']}, or unknown. Deleting it rather "
          f"than leaving it.")
    answer = admin.call("DELETE", f"/users/{name}")
    if current_user(admin) is None and not EveApi(host).login(name, password):
        print(f"deleted {name}; its password stays in Vault. If the session view shows {ACCOUNT['role']} and only "
              f"admin_view disagrees, drop admin_view from role_readback in eve/design-lab.yaml; otherwise correct the "
              f"roles table there from the web UI. Then run make eve-design-lab-account again (ADR 0093).")
        return 1
    print(f"EVE-NG did not delete {name} ({answer.get('code')} {answer.get('message')}): delete it now in the web UI "
          f"as admin (Management -> User management). It may hold a broader role than {ACCOUNT['role']}.")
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
        f"{listing}; eve/design-lab.yaml {'matches' if table_matches(listing) else 'does not match'} it"
    lines = [
        f"- account: {who.get('username')!r}, role {who.get('role')!r}, folder {who.get('folder')!r}",
        f"- role: the account's own session (GET /api/auth) says {own!r} ({role_name(own)}); admin's view "
        f"(GET /api/users/{ACCOUNT['username']}) says {admin_view!r} ({role_name(admin_view)})",
        f"- role encoding (GET /api/list/roles): {encoding}",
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
    lines.append("- (b) stop or edit: not attempted by this probe; the owner's check is in ADR 0093")
    return lines


def probe(host: str, admin_user: str, admin_password: str) -> int:
    status, stored, _ = stored_account()
    if status != 200 or not stored:
        print(f"Vault answered {status} for {DATA_PATH}: make eve-design-lab-account first")
        return 1
    svc, admin = ReadOnlyEve(host), ReadOnlyEve(host)
    if not svc.login(ACCOUNT["username"], stored["password"]):
        print(f"{ACCOUNT['username']} cannot log in with the Vault password: make eve-design-lab-account")
        return 1
    if not admin.login(admin_user, admin_password):
        print("EVE-NG refused the admin login (EVE_USERNAME / EVE_PASSWORD in .env)")
        return 1
    print(f"V-06 probe as {ACCOUNT['username']} (read only, ADR 0093):")
    print("\n".join(probe_report(svc, admin)))
    return 0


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
