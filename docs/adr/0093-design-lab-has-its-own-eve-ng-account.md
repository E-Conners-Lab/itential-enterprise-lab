# 0093 — design-lab has its own EVE-NG account, and what it can touch is measured

- **Status:** proposed (applied when the owner runs the steps below; V-06 (b) is an owner check); amended
  2026-12-01 (the role encoding and its fail-safe, below)
- **Date:** 2026-12-01
- **Related:** ADR 0084 (the skills lab, the second lab on EVE-NG), ADR 0091 (design-lab's management range), ADR 0092
  (design-lab's Vault subtree, where this account's password lives)

## Context

The separate design-lab project (ADR 0091) creates, starts, stops and deletes one EVE-NG lab per design, at
`/design-lab/dsn-<id>.unl`. Its spec 06 (LR-4) asks for its own EVE-NG account: everything in this repository uses the
`admin` login from `.env`, and design-lab must not.

design-lab's code refuses any mutating call outside its folder. But that guard binds only design-lab's own tools, and
Claude Code runs as the macOS user who can read the account's password. design-lab's hard gate V-06 (its spec 05)
therefore asks what the account itself can do in EVE-NG:

- (a) can it see the running nodes of labs other users started? (EVE-NG Pro runs nodes per user.)
- (b) can it stop or edit `/enterprise.unl` or `/skills-lab.unl`?

design-lab's next step depends on each answer.

EVE-NG Pro has three roles: `admin`, `editor` and `user`. Vendor material says a `user` cannot create or edit labs,
an `editor` can create labs and folders, and a user can be locked to its own folder. None of this was measured on this
EVE-NG (Pro 6.5.0-27).

## Decision

1. **The account `svc-design-lab`, role `editor`** (`eve/design-lab.yaml`). `editor` is the least role that can create,
   start, stop and delete labs; `user` cannot create one. It works in the folder `/design-lab`, which the script
   creates.
2. **Its password exists only in production's Vault**, at `lab/data/design-lab/_platform/eve` (`{username, password}`,
   ADR 0092's layout, which design-lab's policy may read). `make eve-design-lab-account`
   (`scripts/eve-design-lab-account.py ensure`) works as follows:
   - It makes the password in memory and writes it to Vault first (cas 0), so EVE-NG never holds a password Vault does
     not. Then it creates the folder and the user with EVE-NG's admin login from `.env`.
   - It proves the account logs in with the Vault password and has the role.
   - Every rerun finishes what an earlier run left: a Vault entry without a user, a user without an entry, or a user the
     web UI made. EVE-NG Pro edits a user with the full object, as `eve-password.yml` does.
   - If the API refuses to create users, the script prints the one manual step (create it in the UI with any temporary
     password). The next run sets the Vault password on it.
   - `ROTATE=1` writes a new Vault version on top of the current one, then sets it in EVE-NG (SEC-14).
   - The password is never printed, never in argv and never in a file.
3. **A read-only probe for V-06**, `make eve-design-lab-probe`. As the account, and as admin to compare, it reads:
   - who EVE-NG says the account is (role, folder);
   - the root folder as the account sees it, and whether its own folder is readable;
   - whether `/api/status` answers (design-lab's budget reads it, V-04);
   - for `/enterprise.unl` and `/skills-lab.unl` (their paths come from the topologies that own them): whether the lab
     and its node list are readable, and how many of the nodes admin has running the account sees as running.

   On EVE-NG a node's start, stop and wipe are `GET`s, so "GET only" would not be read only. Every request passes an
   allowlist of read endpoints, anchored at both ends, before anything is sent. The output is design-lab's evidence for
   V-06 (a) and the read half of (b).
4. **V-06 (b) is an owner check, not code.** A stop or edit that succeeds *is* the change the gate is about. No
   automated attempt is provably harmless: on EVE-NG Pro a stop acts on a per-user instance whose state admin's view
   does not show. So the attempt is left to the owner, on the scratch lab only (below).
5. **Folder lock, if this EVE-NG offers it.** In the web UI, lock `svc-design-lab` to `/design-lab`. After that, the
   probe's root listing should show no `/enterprise.unl` or `/skills-lab.unl`, which would answer most of (b) by
   itself. Owner step, because the field is not in the API this repository has measured.

## Consequences

- EVE-NG's own logs and the lab owner column name `svc-design-lab`, not `admin`, for everything design-lab does.
- An `editor` can, by its role, edit labs in folders it can reach. Until the probe and the owner check say otherwise,
  assume it can reach the root. design-lab then needs its dated waiver (W-5) and Claude Code deny rules for direct EVE-NG
  calls before a live deploy (its spec 05). This repository does not decide that.
- Rotation is `make eve-design-lab-account ROTATE=1`. design-lab reads the password from Vault on each login, so it
  needs no change.
- The POD number is the lowest free one in 1-127. That is an assumption from EVE-NG's API examples, checked by the
  first run's read-back.

## Alternatives considered

- **Role `user`.** Least privilege on paper, but it cannot create labs, and design-lab's whole job is creating them.
- **Role `admin`, or reuse `admin`.** design-lab would hold the keys to every lab and to EVE-NG's own settings.
- **An automated stop or edit attempt.** It would answer (b) directly, but on a lab someone depends on. Even a "no-op"
  edit rewrites the `.unl` file, and a stop on a per-user instance can hit what admin's view does not show.

## Applying it (owner, from the Mac Mini that holds `.env`, NordVPN off)

```bash
make vault-login
make eve-design-lab-account
make eve-design-lab-probe
```

Run `make vault-login` in your own terminal. Expected: "proven: svc-design-lab logs in with the password in Vault and
reads back as editor", then the probe's lines. Paste the probe's lines into design-lab's `reports/p0-gate.md` (V-06 (a) and
the read half of (b)). Nothing here starts, stops or edits a lab.

**The owner's V-06 (b) check (only with your go, scratch lab only, never `/enterprise.unl`):**

1. Stop the scratch lab with its own tooling, and confirm every node is stopped:
   `eve/build.py --topology topology/skills-lab.yaml stop`, then `... status` (load `.env` first).
2. In a private browser window, log in to EVE-NG as `svc-design-lab`. `.venv/bin/python scripts/eve-design-lab-account.py
   clip` puts the password from Vault on the clipboard without printing it; copy something else afterwards.
3. Open `/skills-lab.unl`:
   - Does it open, and read-only or editable?
   - Open one node's Edit dialog, change nothing, and press **Cancel**.
   - Right-click a stopped node and note whether Start/Stop are offered. Do not press them: on EVE-NG Pro a Start would
     run a second copy of the node on the shared management network.
4. Record the answers in design-lab's `reports/p0-gate.md`. If anything is editable, design-lab's W-5 waiver and deny
   rules apply before its first live deploy. Restart the scratch lab with its own tooling if you want it back.

## Amendment 2026-12-01 — the role goes through a table, and a broader role never stays behind

**What happened.** The owner's first `make eve-design-lab-account` sent `"role": "editor"` in `POST /api/users`. The
read-back then answered `svc-design-lab has role 'admin', not 'editor'` and the run stopped, with the account left in
place and a re-run that would have PUT the same value.

**What the sources say** (read 2026-12-01; nothing was sent to this EVE-NG):

- EVE-NG's API how-to lists the roles with `GET /api/list/roles`: `{"admin": "Administrator", "editor": "Editor",
  "user": "User"}`. Its `POST /api/users` and `PUT /api/users/<name>` examples send the key (`"role": "user"`).
- EVE-NG's 2016 source (a public copy of `api.php` and its users module) stores the role as sent, unchecked. Its
  `GET /api/users/<name>` and `GET /api/users/` select the literal `"admin"` as every user's role. `GET /api/auth`
  answers from the session, with the stored role that the permission checks use.

So the run has two explanations, and admin's view alone cannot tell them apart. (1) This EVE-NG Pro encodes roles
differently and stored admin. (2) The account is an editor, and admin's view says admin for everyone.

**Decision.**

1. **A roles table in `eve/design-lab.yaml`**, least privilege first: `name`, the `api` value sent and read back, and
   the `label` the web UI shows. Its rows are the how-to's. It is the one place to correct the encoding. Before writing
   anything (Vault included), `ensure` compares it with `GET /api/list/roles`; a mismatch stops the run and prints both.
   If EVE-NG does not answer that call, the read-back alone decides.
2. **Two read-back views (`role_readback`):** `session` (the account's own `GET /api/auth`, the role EVE-NG enforces)
   and `admin_view` (admin's `GET /api/users/<name>`). Every view must map to `editor`. A value the table lacks, or a
   view that cannot be read, counts as unknown, and unknown ranks as broadest.
3. **No PUT on a role the table does not know.** If a read-back value of an existing account is not in the table, the
   run changes nothing, prints the value and asks for the table to be corrected.
4. **The fail-safe deletes.** After a create or PUT, a role that reads back broader than `editor`, or unknown, means the
   account is deleted, and the run then checks that it is gone and cannot log in. Demoting would need a PUT with the
   encoding that just failed. The account holds no labs, and its password stays in Vault for the next run. If EVE-NG
   refuses the delete, the run says to delete the account in the web UI now. A narrower role (`user`) is reported and
   left in place, since it grants less than intended.
5. **The probe prints both views and the encoding**, read only (`GET /api/list/roles` joins its allowlist). That is how
   to tell (1) from (2) without changing anything.

**Owner steps for the account the 2026-12-01 run left** (from the Mac Mini that holds `.env`, NordVPN off; nothing
starts, stops or edits a lab):

1. `make eve-design-lab-probe`. It works now, because the account logs in with the Vault password. Read its `role:` and
   `role encoding` lines.
2. If the session says `'editor'` and only admin's view says `'admin'`, it is case (2). Remove `admin_view` from
   `role_readback` in a one-line PR; the account needs no change.
3. Otherwise it is case (1). Set the role to Editor in the web UI (Management -> User management), run the probe again,
   and correct the roles table from its `role:` and `role encoding` lines. Then `make eve-design-lab-account`: with the
   table right, it reads `editor` back and changes nothing.
4. Until step 1 is done, assume `svc-design-lab` may be an admin. Its password is only in Vault.

`tests/test_design_lab_eve_account.py` covers each rule against a fake EVE-NG: the owner's run, a PUT that reads back
broader, a refused delete, a narrower role, unmapped values in either view, a hard-coded admin view, and a corrected
numeric table.
