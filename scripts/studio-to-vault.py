#!/usr/bin/env python3
"""control-plane Studio B0 (its PID Amendment v3.1): svc-studio's password into production's Vault, and the one
AppRole that may read it (`make studio-vault`, after `make studio-access` and `make vault-login`).

    .venv/bin/python scripts/studio-to-vault.py            store it, write the policy and the AppRole, prove both
    .venv/bin/python scripts/studio-to-vault.py --rotate   replace a stored password (the play made a new one)
    .venv/bin/python scripts/studio-to-vault.py --login-check   does svc-studio's stored password log in? (status only)
    .venv/bin/python scripts/studio-to-vault.py --role-check    is svc-studio held to the narrow role? (make studio-role-check)

1. Reads SVC_STUDIO_PROD_PASSWORD from the mode-600 file studio-access.yml wrote outside this repo.
2. Writes it to lab/studio/svc-studio (cas 0: only if nothing is there; --rotate replaces the current version).
   studio/* is under no reader's policy, so neither the Platform nor the Gateway can resolve it.
3. Policy itential-studio-proxy (the lab-admin login writes only itential-* policies): read on that one path. AppRole studio-proxy: that policy only; its secret IDs and tokens work
   only from the Mac mini's address (topology/ipam.yaml home_lan.mcp_clients); a token lives 5 minutes (10 at most).
   The role allows secret IDs of up to 30 days and unlimited uses, for control-plane's lean B1 studio client, which
   keeps one in a 0600 file in the owner's home (`studio approle-renew`, owner decision 2026-11-28). This script's own
   probes mint single-use, 10-minute secret IDs.
4. Proves it from here: a fresh secret ID logs in, reads the path (200) and is refused another (403).
5. Deletes the file. From then on the password is in Vault only.
Nothing secret is printed, written elsewhere, or put in argv. Token: production's administrator token (make vault-login).
"""

from __future__ import annotations

import importlib.util
import json
import os
import stat
import sys
import urllib.error
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
_SPEC = importlib.util.spec_from_file_location(
    "deploy_key", ROOT / "scripts" / "deploy-key-to-vault.py"
)
dk = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(dk)

ENV_FILE = (
    Path.home() / ".config" / "itential-enterprise-lab" / "studio" / "svc-studio.env"
)
PASSWORD_ENV = "SVC_STUDIO_PROD_PASSWORD"
USERNAME = "svc-studio"
SECRET_PATH = "studio/svc-studio"  # under the KV mount
ROLE = "studio-proxy"
# the lab-admin login may write only itential-* policies (vault-prod-config.yml lab_admin_policy)
POLICY = "itential-studio-proxy"
CLIENT_HOST = "mac-mini"
SECRET_ID_TTL = 2_592_000  # 30 days, the role maximum: control-plane lean B1 (owner decision 2026-11-28)
PROBE_SECRET_ID = {"ttl": 600, "num_uses": 1}  # this script's own checks stay single-use and short
TOKEN_TTL, TOKEN_MAX_TTL = 300, 600
REFUSED_PROBE = "services/netbox"  # a path the role must not read


def client_cidr() -> str:
    ipam = yaml.safe_load((ROOT / "topology" / "ipam.yaml").read_text())
    clients = [
        c for c in ipam["home_lan"]["mcp_clients"] if c["hostname"] == CLIENT_HOST
    ]
    if len(clients) != 1 or not clients[0].get("dhcp_reservation"):
        sys.exit(
            f"topology/ipam.yaml has no single reserved address for {CLIENT_HOST} - nothing done"
        )
    return f"{clients[0]['address']}/32"


def read_password() -> str:
    if not ENV_FILE.is_file():
        sys.exit(
            f"{ENV_FILE} is missing: run make studio-access first (or the password is already in Vault)"
        )
    st = ENV_FILE.stat()
    if stat.S_IMODE(st.st_mode) != 0o600 or st.st_uid != os.getuid():
        sys.exit(f"{ENV_FILE} must be mode 600 and yours - nothing done")
    for line in ENV_FILE.read_text().splitlines():
        if line.startswith(PASSWORD_ENV + "="):
            value = line.split("=", 1)[1].strip()
            if value:
                return value
    sys.exit(f"{ENV_FILE} has no {PASSWORD_ENV} - nothing done")


def call(
    addr: str, tok: str | None, method: str, path: str, body: dict | None = None
) -> tuple[int, dict]:
    """(status, the parsed body) - only for responses this script needs a field of; callers never print a body."""
    headers = {"X-Vault-Token": tok} if tok else {}
    req = urllib.request.Request(
        f"{addr}/v1/{path}",
        method=method,
        headers=headers,
        data=json.dumps(body).encode() if body is not None else None,
    )
    try:
        with urllib.request.urlopen(req, context=dk.CTX, timeout=30) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        return e.code, {}


PLATFORM_URL = "https://itential.lab.internal"  # README: nginx on iap-lb in front of the Platform nodes


def _stored_creds() -> dict | None:
    """svc-studio's stored login, fetched the way the B0 launcher does: one single-use secret ID, the AppRole, memory
    only. Never printed. None (with the statuses printed) when it cannot be read."""
    vault = dk.V["vault"]
    addr, tok = dk.VAULT["prod"]["url"], dk.token("prod")
    mount, approle = vault["kv_mount"], vault["approle_mount"]
    s1, role_id = call(addr, tok, "GET", f"auth/{approle}/role/{ROLE}/role-id")
    s2, secret = call(addr, tok, "POST", f"auth/{approle}/role/{ROLE}/secret-id", PROBE_SECRET_ID)
    s3, login = call(addr, None, "POST", f"auth/{approle}/login",
                     {"role_id": role_id.get("data", {}).get("role_id", ""),
                      "secret_id": secret.get("data", {}).get("secret_id", "")})
    role_tok = login.get("auth", {}).get("client_token", "")
    s4, stored = call(addr, role_tok, "GET", f"{mount}/data/{SECRET_PATH}") if role_tok else (0, {})
    if role_tok:
        dk.vault(addr, role_tok, "POST", "auth/token/revoke-self")
    creds = stored.get("data", {}).get("data", {})
    if (s1, s2, s3, s4) != (200, 200, 200, 200) or not creds.get("password"):
        print(f"could not read the stored password: role-id {s1}, secret-id {s2}, login {s3}, read {s4} - nothing tried")
        return None
    return creds


def _platform(method: str, path: str, token: str = "", body: dict | None = None) -> tuple[int, bytes]:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Cookie"] = f"token={token}"
    req = urllib.request.Request(f"{PLATFORM_URL}{path}", method=method, headers=headers,
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, context=dk.CTX, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""


def _platform_login(creds: dict) -> tuple[int, str]:
    status, raw = _platform("POST", "/login", body={"username": creds.get("username", USERNAME),
                                                     "password": creds["password"]})
    if status != 200:
        return status, ""
    text = raw.decode().strip()
    try:  # the token comes back as a JSON string or as {"token": ...} (as the builder's auth.py reads it)
        parsed = json.loads(text)
        return status, parsed if isinstance(parsed, str) else str(parsed.get("token", ""))
    except ValueError:
        return status, text


def login_check() -> int:
    """Data-plane truth for make studio-disable/-enable: does svc-studio's stored password still log in? A token a
    successful login returns is logged out at once."""
    creds = _stored_creds()
    if creds is None:
        return 1
    status, token = _platform_login(creds)
    if token:
        _platform("POST", "/logout", token)
    print(f"svc-studio login with the stored password: HTTP {status} "
          f"({'LOGS IN: the account is enabled' if status == 200 else 'refused: the account cannot log in'})")
    return 0


# make studio-role-check: what the narrow role (itential/studio/roles.yaml) lets svc-studio do, seen from its own
# session. Every refusal probe targets something that does not exist, so a role that wrongly allowed it would still
# change nothing (404/400 instead of 401/403 - and the check fails).
ROLE_ALLOWED_PROBES = [
    ("GET", "/automation-studio/projects?limit=1", None),
    ("GET", "/automation-studio/workflows?limit=1", None),
    ("GET", "/operations-manager/jobs?limit=1", None),
    ("GET", "/integrations", None),
]
# (path, list key): must answer 200 with at least one entry. Gateway Manager answers 200 with nothing when the group
# lacks its built-in roles or the cluster, so a 200 alone proves nothing here (2026-11-28).
ROLE_VISIBLE_PROBES = [
    ("/gateway_manager/v1/gateways", "results"),
]
ROLE_REFUSED_PROBES = [  # (method, path, body, the method it exercises)
    ("POST", "/configuration_manager/devices/studio-role-check-absent/configuration", {"config": "! studio role check"},
     "ConfigurationManager.applyDeviceConfig"),
    ("POST", "/mop/RunCommand", {"command": "show clock", "device": "studio-role-check-absent"}, "MOP.RunCommand"),
    ("DELETE", "/automation-studio/admin/projects/000000000000000000000000", None, "AutomationStudio.adminDeleteProject"),
    ("GET", "/authorization/accounts?limit=1", None, "Authorization.getAccounts"),
    ("PATCH", "/authorization/groups/000000000000000000000000", {"updates": {}}, "Authorization.updateGroup"),
    ("PUT", "/adapters/studio-role-check-absent/stop", None, "Adapters.stopAdapter"),
    ("PUT", "/applications/studio-role-check-absent/stop", None, "Applications.stopApplication"),
]
# integration writes have no REST route of their own: the account's method list (whoami) must simply not hold them
ROLE_FORBIDDEN_PREFIXES = ("dcim_devices_create", "dcim_devices_update", "dcim_devices_delete", "createIncident",
                           "updateIncident", "applyDeviceConfig", "RunCommand", "adminDeleteProject")
REFUSED = (401, 403)


def _oracle_methods() -> set[str]:
    oracle = yaml.safe_load((ROOT / "itential" / "studio" / "roles.yaml").read_text())["prod"]
    custom = {f"{m['provenance']}/{m['name']}" for role in oracle["custom"] for m in role["methods"]}
    return custom | set(oracle["builtin_methods"])  # what gateway:read and service:run bring, measured


def role_check() -> int:
    creds = _stored_creds()
    if creds is None:
        return 1
    status, token = _platform_login(creds)
    if status != 200 or not token:
        print(f"svc-studio login: HTTP {status} - is it enabled (make studio-enable)? nothing checked")
        return 1
    failures: list[str] = []
    try:
        s, raw = _platform("GET", "/whoami", token)
        who = json.loads(raw or b"{}")
        who = who.get("data", who)
        held = {f"{p}/{n}" for p, names in (who.get("methods") or {}).items() for n in names}
        want = _oracle_methods()
        extra, missing = sorted(held - want), sorted(want - held)
        forbidden = sorted(h for h in held if h.split("/", 1)[1].startswith(ROLE_FORBIDDEN_PREFIXES))
        print(f"whoami {s}: svc-studio holds {len(held)} methods; the oracle names {len(want)}")
        if extra:
            failures.append(f"held but not in the oracle: {extra}")
        if missing:
            failures.append(f"in the oracle but not held: {missing}")
        if forbidden:
            failures.append(f"forbidden methods held: {forbidden}")
        for method, path, body in ROLE_ALLOWED_PROBES:
            s, _ = _platform(method, path, token, body)
            print(f"  allowed? {method} {path.split('?')[0]}: {s} (want 200)")
            if s != 200:
                failures.append(f"{method} {path} answered {s}, want 200")
        for path, key in ROLE_VISIBLE_PROBES:
            s, raw = _platform("GET", path, token)
            found = json.loads(raw or b"{}").get(key) if s == 200 else None
            count = len(found) if isinstance(found, list) else 0
            print(f"  visible? GET {path}: {s}, {count} found (want 200, at least 1)")
            if s != 200 or count == 0:
                failures.append(f"{path} answered {s} with {count} {key}: Gateway5 is not visible to svc-studio")
        for method, path, body, name in ROLE_REFUSED_PROBES:
            s, _ = _platform(method, path, token, body)
            print(f"  refused? {name}: {s} (want 401/403)")
            if s not in REFUSED:
                failures.append(f"{name} answered {s}, want 401/403")
    finally:
        _platform("POST", "/logout", token)
    print("ROLE CHECK PASS" if not failures else "ROLE CHECK FAIL:\n  " + "\n  ".join(failures))
    return 0 if not failures else 1


def _role_and_proof(addr: str, tok: str, mount: str, approle: str, data_path: str, cidr: str) -> int:
    """Steps 3 and 4: write the policy and the AppRole, then prove them from this Mac."""
    # 3. the policy and the AppRole
    policy = f'path "{data_path}" {{\n  capabilities = ["read"]\n}}\n'
    for status, what in (
        (
            dk.vault(
                addr, tok, "PUT", f"sys/policies/acl/{POLICY}", {"policy": policy}
            ),
            f"policy {POLICY}",
        ),
        (
            dk.vault(
                addr,
                tok,
                "POST",
                f"auth/{approle}/role/{ROLE}",
                {
                    "token_policies": [POLICY],
                    "token_type": "service",
                    "token_ttl": TOKEN_TTL,
                    "token_max_ttl": TOKEN_MAX_TTL,
                    "token_bound_cidrs": [cidr],
                    "secret_id_ttl": SECRET_ID_TTL,
                    "secret_id_num_uses": 0,
                    "secret_id_bound_cidrs": [cidr],
                    "bind_secret_id": True,
                },
            ),
            f"AppRole {ROLE}",
        ),
    ):
        if status not in (200, 204):
            print(
                f"Vault answered {status} writing {what} - the password is stored, the file is kept"
            )
            return 1
        print(f"written: {what}")

    # 4. prove it from here: one fresh single-use secret ID, a login, one allowed read and one refused read
    s1, role_id = call(addr, tok, "GET", f"auth/{approle}/role/{ROLE}/role-id")
    s2, secret = call(addr, tok, "POST", f"auth/{approle}/role/{ROLE}/secret-id", PROBE_SECRET_ID)
    s3, login = call(
        addr,
        None,
        "POST",
        f"auth/{approle}/login",
        {
            "role_id": role_id.get("data", {}).get("role_id", ""),
            "secret_id": secret.get("data", {}).get("secret_id", ""),
        },
    )
    role_tok = login.get("auth", {}).get("client_token", "")
    allowed = dk.vault(addr, role_tok, "GET", data_path) if role_tok else 0
    refused = (
        dk.vault(addr, role_tok, "GET", f"{mount}/data/{REFUSED_PROBE}")
        if role_tok
        else 0
    )
    if role_tok:
        dk.vault(addr, role_tok, "POST", "auth/token/revoke-self")
    print(
        f"proof from this Mac: role-id {s1}, secret-id {s2}, login {s3}, read {SECRET_PATH} {allowed} (want 200), "
        f"read {REFUSED_PROBE} {refused} (want 403)"
    )
    if (s1, s2, s3, allowed, refused) != (200, 200, 200, 200, 403):
        print(
            "the AppRole does not behave as intended - the file is kept; fix and re-run with --rotate"
        )
        return 1
    return 0


def role_only() -> int:
    """Re-apply the policy and the AppRole to a password already in Vault; no password file needed."""
    vault = dk.V["vault"]
    addr, tok = dk.VAULT["prod"]["url"], dk.token("prod")
    mount, approle = vault["kv_mount"], vault["approle_mount"]
    data_path, meta_path = f"{mount}/data/{SECRET_PATH}", f"{mount}/metadata/{SECRET_PATH}"
    have, _ = call(addr, tok, "GET", meta_path)
    if have != 200:
        print(f"Vault answered {have} for {meta_path}: no stored password (make studio-vault) - nothing done")
        return 1
    return _role_and_proof(addr, tok, mount, approle, data_path, client_cidr())


def main(argv: list[str]) -> int:
    if argv == ["--login-check"]:
        return login_check()
    if argv == ["--role-check"]:
        return role_check()
    if argv == ["--role"]:
        return role_only()
    if argv not in ([], ["--rotate"]):
        print(__doc__.split("\n\n")[1])
        return 2
    rotate = argv == ["--rotate"]
    vault = dk.V["vault"]
    addr, tok = dk.VAULT["prod"]["url"], dk.token("prod")
    mount, approle = vault["kv_mount"], vault["approle_mount"]
    data_path, meta_path = (
        f"{mount}/data/{SECRET_PATH}",
        f"{mount}/metadata/{SECRET_PATH}",
    )
    cidr = client_cidr()
    password = read_password()

    # 2. the secret
    have, meta = call(addr, tok, "GET", meta_path)
    if have == 200 and not rotate:
        print(
            f"Vault already holds {data_path}; run with --rotate if studio-access made a new password - nothing done"
        )
        return 1
    if have not in (200, 404):
        print(
            f"Vault answered {have} for {meta_path} (token expired? make vault-login) - nothing done"
        )
        return 1
    cas = int(meta.get("data", {}).get("current_version", 0)) if have == 200 else 0
    stored = dk.vault(
        addr,
        tok,
        "POST",
        data_path,
        {"options": {"cas": cas}, "data": {"username": USERNAME, "password": password}},
    )
    if stored != 200:
        print(
            f"Vault answered {stored} writing {data_path} - nothing else done, the file is kept"
        )
        return 1
    print(f"stored: {data_path} (cas {cas})")

    if _role_and_proof(addr, tok, mount, approle, data_path, cidr) != 0:
        return 1

    # 5. the password now lives in Vault only
    ENV_FILE.unlink()
    print(f"deleted: {ENV_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
