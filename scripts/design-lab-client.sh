#!/bin/bash
# ADR 0092: one client Mac's side of the separate design-lab project's Vault login. Whoever logs in with this Mac's
# AppRole (design-lab-<hostname>, bound to its address in topology/ipam.yaml home_lan.mcp_clients) holds policy
# itential-design-lab for at most an hour: read and write lab/design-lab/<lab-id>/..., read lab/design-lab/_platform/...
# design-lab itself logs in at the start of a session and keeps the token in memory only; this script puts the role and
# secret IDs where design-lab reads them (this Keychain, service KEYCHAIN_SERVICE, accounts role-id and secret-id), the
# same delivery as the production MCP's (scripts/mcp-client.sh, ADR 0083).
#
#   check        logs in, prints the token's policies, lifetime and what it may do on design-lab's paths, then
#                revokes it - never the token
#   unwrap       on the new Mac: asks for a wrapping token without echoing it, unwraps the Mac's role and secret IDs
#                straight into this Keychain, then runs check
#   enrol NAME   ADMIN, on Mac NAME itself: a new secret ID straight into this Keychain, then every older one of NAME's
#                destroyed
#   wrap NAME    ADMIN, in YOUR terminal: a new secret ID for Mac NAME, response-wrapped (single use, WRAP_TTL), and
#                NAME's older ones destroyed; prints the wrapping token, the one value this script ever shows
#   revoke NAME  ADMIN: destroys every secret ID of NAME's AppRole; that Mac can no longer log in, though a token it
#                already holds stays valid until it expires (at most an hour)
#
# Stock macOS only (bash 3.2, curl, plutil, security), so it runs on a Mac without the repo: copy it with
# docs/lab-root-ca.crt beside it (DESIGN_LAB_CA overrides). Vault is reached at its VIP under its own name, so the Mac
# needs a route to the lab but no lab.internal resolver. ADMIN commands read the owner's lab-admin token from
# VAULT_ADMIN_FILE (make vault-login). No secret goes into argv, a file or a here-string (which bash 3.2 writes to a
# temporary file): values move through pipes and file descriptors only. tests/test_design_lab_vault.py ties the
# constants below to itential/versions.yaml.
set -eu

VAULT_HOST=vault.lab.internal
VAULT_PORT=8200
VAULT_VIP=10.100.0.41
APPROLE_MOUNT=approle
APPROLE_PREFIX=design-lab-
KV_MOUNT=lab
KV_PATH=design-lab
PLATFORM_PATH=design-lab/_platform
WRAP_TTL=10m
KEYCHAIN_SERVICE=design-lab-vault

here=$(cd "$(dirname "$0")" && pwd)
if [ -n "${DESIGN_LAB_CA:-}" ]; then CA=$DESIGN_LAB_CA
elif [ -f "$here/../docs/lab-root-ca.crt" ]; then CA=$here/../docs/lab-root-ca.crt
else CA=$here/lab-root-ca.crt; fi
ADMIN_FILE=${VAULT_ADMIN_FILE:-$HOME/.config/itential-enterprise-lab/vault-admin-token}

die() { echo "design-lab-client: $*" >&2; exit 1; }

# vcall METHOD PATH [TOKEN-VAR] [WRAP-TTL]: the body on stdin, the token from a file descriptor; sets $code and $body
vcall() {
  local method=$1 path=$2 tok=${3:-} wrap=${4:-} out
  [ -f "$CA" ] || die "no lab CA at $CA (set DESIGN_LAB_CA)"
  if [ -n "$tok" ]; then
    out=$(curl -s -m 20 --cacert "$CA" --resolve "$VAULT_HOST:$VAULT_PORT:$VAULT_VIP" -X "$method" \
            -H 'Content-Type: application/json' -H @<(printf 'X-Vault-Token: %s\n' "${!tok}") \
            ${wrap:+-H "X-Vault-Wrap-TTL: $wrap"} --data-binary @- -w '\n%{http_code}' \
            "https://$VAULT_HOST:$VAULT_PORT/v1/$path") || out=$'\n000'
  else
    out=$(curl -s -m 20 --cacert "$CA" --resolve "$VAULT_HOST:$VAULT_PORT:$VAULT_VIP" -X "$method" \
            -H 'Content-Type: application/json' --data-binary @- -w '\n%{http_code}' \
            "https://$VAULT_HOST:$VAULT_PORT/v1/$path") || out=$'\n000'
  fi
  code=${out##*$'\n'}
  body=${out%$'\n'*}
}

# jget KEYPATH: one value out of the JSON on stdin (plutil reads JSON; array elements are numbered keys)
jget() { plutil -extract "$1" raw -o - - 2>/dev/null; }
# jlist KEYPATH: a JSON array on stdin as one comma-separated line
jlist() {
  local j i=0 v out=''
  j=$(cat)
  while v=$(printf '%s' "$j" | jget "$1.$i"); do out="${out:+$out,}$v"; i=$((i + 1)); done
  printf '%s' "$out"
}

kc_get() { security find-generic-password -s "$KEYCHAIN_SERVICE" -a "$1" -w 2>/dev/null; }
# kc_put ACCOUNT VALUE-VAR: security reads the command on stdin, so the value never reaches its argv
kc_put() {
  printf 'add-generic-password -U -s %s -a %s -w %s\n' "$KEYCHAIN_SERVICE" "$1" "${!2}" | security -i >/dev/null 2>&1
  [ "$(kc_get "$1")" = "${!2}" ] || die "could not store $1 in the Keychain"
}

admin_token() {
  [ -s "$ADMIN_FILE" ] || die "no administrator token: make vault-login first (in your own terminal)"
  at=$(tr -d '\n' < "$ADMIN_FILE")
}

# a client Mac's AppRole; NAME is a hostname from itential/versions.yaml vault.design_lab.clients
approle() { case "${1:-}" in ''|-*|*[!a-z0-9-]*) die "name a client Mac (a hostname, a-z 0-9 -)";; esac; printf '%s%s' "$APPROLE_PREFIX" "$1"; }

# login_report ROLE-ID-VAR SECRET-ID-VAR: logs in, prints what the token is and may do (never the token), revokes it
login_report() {
  local vt pol ttl own plat other
  vcall POST "auth/$APPROLE_MOUNT/login" < <(printf '{"role_id":"%s","secret_id":"%s"}' "${!1}" "${!2}")
  [ "$code" = 200 ] || die "Vault refused the login (HTTP $code): wrong Mac address, or this Mac's secret ID was revoked"
  vt=$(printf '%s' "$body" | jget auth.client_token)
  pol=$(printf '%s' "$body" | jlist auth.token_policies)
  ttl=$(printf '%s' "$body" | jget auth.lease_duration)
  body=''
  vcall POST sys/capabilities-self vt < <(printf '{"paths":["%s","%s","%s"]}' \
    "$KV_MOUNT/data/$KV_PATH/check/automation" "$KV_MOUNT/data/$PLATFORM_PATH/eve" "$KV_MOUNT/data/devices/automation")
  if [ "$code" = 200 ]; then
    own=$(printf '%s' "$body" | jlist "data.$KV_MOUNT/data/$KV_PATH/check/automation")
    plat=$(printf '%s' "$body" | jlist "data.$KV_MOUNT/data/$PLATFORM_PATH/eve")
    other=$(printf '%s' "$body" | jlist "data.$KV_MOUNT/data/devices/automation")
  fi
  printf '{}' | { vcall POST auth/token/revoke-self vt; } || true
  unset vt
  printf 'login accepted: policies=%s, valid for %s min\n' "$pol" $(( ttl / 60 ))
  printf '  %s/<lab-id>/...: %s\n  %s/...: %s\n  any other lab secret: %s\n' \
    "$KV_PATH" "${own:-?}" "$PLATFORM_PATH" "${plat:-?}" "${other:-?}"
}

check() {
  local rid sid
  rid=$(kc_get role-id) && sid=$(kc_get secret-id) || die "no role or secret ID in this Keychain: run unwrap (or enrol) first"
  login_report rid sid
  unset sid
}

# new_secret ROLE: a fresh secret ID for ROLE; sets $rid, $sid and $acc (needs $at)
new_secret() {
  vcall GET "auth/$APPROLE_MOUNT/role/$1/role-id" at < <(printf '')
  [ "$code" = 200 ] || die "no AppRole $1 (HTTP $code): make vault-design-lab first"
  rid=$(printf '%s' "$body" | jget data.role_id)
  vcall POST "auth/$APPROLE_MOUNT/role/$1/secret-id" at < <(printf '{}')
  [ "$code" = 200 ] || die "could not create a secret ID for $1 (HTTP $code)"
  sid=$(printf '%s' "$body" | jget data.secret_id)
  acc=$(printf '%s' "$body" | jget data.secret_id_accessor)
  body=''
}

# destroy_one ROLE ACCESSOR
destroy_one() {
  printf '{"secret_id_accessor":"%s"}' "$2" | { vcall POST "auth/$APPROLE_MOUNT/role/$1/secret-id-accessor/destroy" at; [ "$code" = 204 ]; }
}

# destroy_secrets ROLE [KEEP-ACCESSOR]: every secret ID of ROLE except KEEP; prints how many went
destroy_secrets() {
  local i=0 a n=0
  vcall LIST "auth/$APPROLE_MOUNT/role/$1/secret-id" at < <(printf '')
  case "$code" in
    200) ;;
    404) echo 0; return ;; # the role holds no secret ID
    *) die "could not list the secret IDs of $1 (HTTP $code): is the administrator login still valid? (make vault-login)" ;;
  esac
  while a=$(printf '%s' "$body" | jget "data.keys.$i"); do
    i=$((i + 1))
    [ "$a" = "${2:-}" ] && continue
    destroy_one "$1" "$a" || die "could not destroy secret ID accessor $a of $1"
    n=$((n + 1))
  done
  echo "$n"
}

case "${1:-}" in
  check)
    check
    ;;
  unwrap)
    read -rs -p "wrapping token: " wt; echo
    vcall POST sys/wrapping/unwrap wt < <(printf '{}')
    unset wt
    [ "$code" = 200 ] || die "unwrap refused (HTTP $code): used already, expired, or mistyped - ask for a new one"
    name=$(printf '%s' "$body" | jget data.name)
    rid=$(printf '%s' "$body" | jget data.role_id)
    sid=$(printf '%s' "$body" | jget data.secret_id)
    body=''
    kc_put role-id rid
    kc_put secret-id sid
    unset rid sid
    echo "stored the role and secret IDs of $(approle "$name") in this Keychain (service $KEYCHAIN_SERVICE)"
    check
    ;;
  enrol)
    role=$(approle "${2:-}")
    admin_token
    new_secret "$role"
    # the new IDs must log in from here before they replace anything in this Keychain
    if ! ( login_report rid sid ); then
      destroy_one "$role" "$acc" || true
      die "the new secret ID of $role did not log in from this Mac (is $2 this Mac?): it was destroyed, this Keychain is unchanged"
    fi
    kc_put role-id rid
    kc_put secret-id sid
    unset sid
    echo "stored a new secret ID of $role in this Keychain (accessor $acc)"
    gone=$(destroy_secrets "$role" "$acc")
    echo "older secret IDs of $role destroyed: $gone"
    unset at
    ;;
  wrap)
    role=$(approle "${2:-}")
    admin_token
    new_secret "$role"
    vcall POST sys/wrapping/wrap at "$WRAP_TTL" \
      < <(printf '{"name":"%s","role_id":"%s","secret_id":"%s"}' "$2" "$rid" "$sid")
    unset sid
    if [ "$code" != 200 ]; then
      destroy_one "$role" "$acc" || true
      die "wrapping refused (HTTP $code): the new secret ID was destroyed"
    fi
    wrapped=$body
    body=''
    # a wrap replaces: the Mac keeps one secret ID, this one, so an unused or leaked older one cannot linger
    gone=$(destroy_secrets "$role" "$acc")
    unset at
    echo "secret ID for $role made (accessor $acc); older ones destroyed: $gone, so $2 is cut off until it unwraps"
    echo "its single-use wrapping token, valid $WRAP_TTL:"
    printf '%s' "$wrapped" | jget wrap_info.token
    unset wrapped
    echo
    echo "on that Mac: scripts/design-lab-client.sh unwrap   (then paste it; it is not echoed)"
    ;;
  revoke)
    role=$(approle "${2:-}")
    admin_token
    vcall GET "auth/$APPROLE_MOUNT/role/$role" at < <(printf '')
    [ "$code" = 200 ] || die "could not read AppRole $role (HTTP $code): a 404 is no such Mac, a 403 an expired administrator login (make vault-login)"
    gone=$(destroy_secrets "$role")
    unset at
    echo "secret IDs of $role destroyed: $gone; it can no longer log in, but a token it already holds stays valid until it expires (at most an hour)"
    ;;
  *)
    sed -n '2,24p' "$0"
    exit 2
    ;;
esac
