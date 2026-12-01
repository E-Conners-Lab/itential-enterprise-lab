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
            "role": ACCOUNT["role"], "expiration": "-1", "pod": pod, "pexpiration": "-1"}


def manual_create_hint() -> str:
    return (f"EVE-NG's API did not create {ACCOUNT['username']}. Create it once in the web UI as admin (Management -> "
            f"User management -> Add user): username {ACCOUNT['username']}, role {ACCOUNT['role'].capitalize()}, any "
            f"temporary password, no expiry; then run make eve-design-lab-account again, which sets the Vault password "
            f"on it and proves the login.")


def ensure(host: str, admin_user: str, admin_password: str, rotate: bool) -> int:
    admin = EveApi(host)
    if not admin.login(admin_user, admin_password):
        print("EVE-NG refused the admin login (EVE_USERNAME / EVE_PASSWORD in .env) - nothing done")
        return 1
    status, stored, version = stored_account()
    if status not in (200, 404):
        print(f"Vault answered {status} for {DATA_PATH} (make vault-login?) - nothing done")
        return 1
    if stored is None or rotate:
        password = new_password()
        written = store_account(password, cas=version)
        if written != 200:
            print(f"Vault answered {written} to the write of {DATA_PATH} (cas {version}) - nothing done in EVE-NG")
            return 1
        print(f"the password is in Vault at {DATA_PATH} ({'rotated' if stored else 'new'})")
    else:
        password = stored["password"]

    ensure_folder(admin)
    user = admin.call("GET", f"/users/{ACCOUNT['username']}")
    obj = user.get("data") if user.get("status") == "success" else None
    if not obj:
        users = admin.call("GET", "/users/").get("data") or {}
        made = admin.call("POST", "/users", user_payload(password, free_pod(users)))
        if made.get("status") != "success":
            print(f"{made.get('code')} {made.get('message')}")
            print(manual_create_hint())
            return 1
        print(f"created EVE-NG user {ACCOUNT['username']} (role {ACCOUNT['role']})")
    elif rotate or obj.get("role") != ACCOUNT["role"] or not EveApi(host).login(ACCOUNT["username"], password):
        # EVE-NG Pro edits a user with the full object (as eve-password.yml does)
        put = admin.call("PUT", f"/users/{ACCOUNT['username']}", {**obj, "password": password, "role": ACCOUNT["role"]})
        if put.get("status") != "success":
            print(f"EVE-NG refused the update of {ACCOUNT['username']}: {put.get('code')} {put.get('message')}")
            return 1
        print(f"set {ACCOUNT['username']}'s password from Vault and its role {ACCOUNT['role']}")

    check = admin.call("GET", f"/users/{ACCOUNT['username']}").get("data") or {}
    if check.get("role") != ACCOUNT["role"]:
        print(f"{ACCOUNT['username']} has role {check.get('role')!r}, not {ACCOUNT['role']!r}")
        return 1
    if not EveApi(host).login(ACCOUNT["username"], password):
        print(f"{ACCOUNT['username']} cannot log in with the Vault password")
        return 1
    print(f"proven: {ACCOUNT['username']} logs in with the password in Vault and has role {ACCOUNT['role']}")
    print("next: make eve-design-lab-probe (read only), then the owner's V-06 check in ADR 0093")
    return 0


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
    lines = [
        f"- account: {who.get('username')!r}, role {who.get('role')!r}, folder {who.get('folder')!r}",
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
