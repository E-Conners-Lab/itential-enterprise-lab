# 0092 — design-lab reads and writes its own Vault subtree, from each Mac with its own AppRole

- **Status:** proposed (applied when the owner runs the steps below)
- **Date:** 2026-12-01
- **Related:** ADR 0065 (production Vault, the lab-admin login), ADR 0083 and its 2026-10-31 amendment (one AppRole per
  client machine, bound to its address, Keychain delivery), ADR 0091 (design-lab's management range)

## Context

`design-lab`, the owner's separate design-lab project (ADR 0091), needs secrets for each lab it builds and the
credentials of the platform accounts it uses. Per lab, it generates at deploy time an automation password, a config
master key and an IKE pre-shared key, and deletes them at teardown. For the platforms it needs an EVE-NG account (ADR
0093), and later NetBox and Itential accounts. Its spec 06 (LR-3) asks this repository for a Vault policy that reaches
only its own paths, and one login per client Mac bound to that Mac. Its tokens last at most an hour, and nothing it
holds is written to disk.

Two facts of this Vault shape the answer. The owner's `lab-admin` login, the only administrator since root was revoked,
can write `itential-*` policies and AppRole roles but no other policy name (`vault-prod-config.yml`). The MCP client
pattern (ADR 0083) already proves address-bound AppRoles per Mac and Keychain delivery on this Vault.

## Decision

1. **One KV subtree, `lab/design-lab/`.** design-lab writes `lab/data/design-lab/<lab-id>/...` (`automation`, `ike-psk`,
   ...) and deletes a lab's entries with their metadata at teardown. The owner keeps the platform credentials at
   `lab/data/design-lab/_platform/{eve,netbox,itential}`. A lab id matches `^[a-z][a-z0-9]{1,7}$`, so it can never be
   `_platform`. `itential/versions.yaml` `vault.design_lab` holds the layout.
2. **One policy, `itential-design-lab`.** It grants `create, read, update, patch, delete` on `lab/data/design-lab/*`,
   `read, list, delete` on `lab/metadata/design-lab/*`, and only `read` (data) and `read, list` (metadata) under
   `_platform/`. The `_platform/` paths are more specific, so Vault applies them there. Spec 06 calls the policy
   `design-lab`. The `itential-` prefix is the only one `lab-admin` may write, so the whole change needs no root token.
   This is tighter than the spec's "read/write" in two ways. First, design-lab cannot overwrite the owner's platform
   credentials. Second, it cannot change a secret's metadata settings or destroy single versions. It still deletes a
   whole entry, all versions at once, which is what teardown needs.
3. **One AppRole per client Mac, `design-lab-<hostname>`**, for the machines in `vault.design_lab.clients`. Today that is
   every machine in `topology/ipam.yaml` `home_lan.mcp_clients`, each of which holds a router reservation. Secret IDs
   and tokens are bound to the Mac's /32. Secret IDs have no TTL and no use limit, so design-lab logs in at the start of
   each session. A token lasts an hour and cannot be renewed past an hour (`token_ttl` = `token_max_ttl` = 3600).
4. **Delivery is the MCP pattern.** `scripts/design-lab-client.sh` stores the role and secret IDs in that Mac's Keychain
   (service `design-lab-vault`, accounts `role-id` and `secret-id`), the contract design-lab reads. It runs on stock
   macOS and never puts a secret in argv, a file or a here-string. Enrolment works two ways. `make design-lab-enrol
   NAME=<mac>` runs on the Mac itself. `make design-lab-wrap NAME=<mac>` gives a single-use, ten-minute wrapping token
   to unwrap on that Mac. Either way the Mac keeps one secret ID. `make design-lab-revoke NAME=<mac>` cuts a Mac off.
   `make design-lab-check` logs in and shows the policies, the lifetime and what the token may do, never a secret.
   Unlike the MCP script, it has no command that prints a token: design-lab logs in itself.
5. **Proven on the real path.** `make vault-design-lab` (`vault-prod-config.yml --tags design-lab`, with `lab-admin`)
   writes the policy and the roles, then checks from the Mac Mini:
   - its own role logs in and every other Mac's role is refused;
   - the token holds only `default` and `itential-design-lab`, for at most an hour;
   - `sys/capabilities-self` returns exactly the policy's capabilities on design-lab's paths, and `deny` on
     `devices/automation`, `services/netbox` and the policy itself.

   The test token and the test secret IDs are then revoked and destroyed.

## Consequences

- design-lab can touch nothing else in Vault: device credentials, the Platform's and Gateway's secrets, the AWS key and
  the MCP signing setup are all outside its policy. A leaked secret ID works only from its Mac's address and gives at
  most an hour per login.
- **This does not separate design-lab from the owner (stated in design-lab's plan).** Claude Code runs as the same macOS
  user that can read the Keychain entry, and the owner's own `lab-admin` login can do far more. The boundary is between
  design-lab and the rest of the lab's secrets, not between design-lab and the person running it.
- The Vault side sees which Mac logged in (the role name), never which design-lab session.
- Removing a Mac from `clients` leaves its role in place: `lab-admin` cannot delete AppRole roles. Run `make
  design-lab-revoke NAME=<mac>` first so the role holds no secret ID.
- The platform entries are the owner's to write: the EVE-NG account's password arrives with ADR 0093 (`_platform/eve`).
  The NetBox and Itential entries come with design-lab's MVP.
- `vault-prod-config.yml` gains one tagged include. A full `make vault-config` now also converges design-lab's part.

## Alternatives considered

- **A policy named `design-lab`** (spec 06's name). It needs a token that may write a non-`itential-` policy, which
  means the temporary setup role of ADR 0083's amendment, or widening `lab-admin`. That is a root-equivalent step for a
  name.
- **Reuse the MCP AppRoles with a second policy.** Fewer roles, but the MCP login would then reach design-lab's secrets
  and design-lab would hold an MCP identity. One identity per concern (SEC-32).
- **Token per design-lab tool call.** Shorter-lived, but a Vault login per call for no added boundary; the token never
  leaves design-lab's memory either way.

## Applying it (owner, from the Mac Mini that holds `.env`, NordVPN off)

```bash
make vault-login
make vault-design-lab
make design-lab-enrol NAME=mac-mini
make design-lab-check
```

Run `make vault-login` in your own terminal. The play prints one line per role ("from mac-mini: HTTP 200", the others
400 or 403) and the live policy check. `make design-lab-check` should report `policies=default,itential-design-lab`,
valid for 60 min, `create,delete,patch,read,update` on the lab paths, `read` on `_platform`, and `deny` elsewhere. To
enrol another Mac, run `make design-lab-wrap NAME=laptop` here, then `scripts/design-lab-client.sh unwrap` on the
laptop (copy the script with `docs/lab-root-ca.crt` if it has no checkout).
