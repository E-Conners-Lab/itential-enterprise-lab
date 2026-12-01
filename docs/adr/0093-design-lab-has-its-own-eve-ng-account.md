# 0093 — design-lab has its own EVE-NG account, and what it can touch is measured

- **Status:** proposed (applied when the owner runs the steps below; V-06 (b) is an owner check); amended
  2026-12-01 (the role is `admin`, the only one EVE-NG Professional offers, below)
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

1. **The account `svc-design-lab`, role `editor`** (`eve/design-lab.yaml`). *Amended 2026-12-01: `admin`, because
   this EVE-NG's licence offers no other role (below).* `editor` is the least role that can create,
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
reads back as admin", then the probe's lines. Paste the probe's lines into design-lab's `reports/p0-gate.md` (V-06 (a) and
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

## Amendment 2026-12-01 — the account is an admin, the only role EVE-NG Professional offers

**What happened.** The owner's first `make eve-design-lab-account` sent `"role": "editor"` in `POST /api/users`. The
read-back answered `svc-design-lab has role 'admin', not 'editor'`, and the run stopped with the account in place.

**Why.** The owner's web UI offers only the Administrator role. EVE-NG Professional is admin-only, and its base licence
allows 2 concurrent admin sessions; further sessions are licensed per session and per role. Editor, User and the
per-folder lock come with the Learning Centre edition or with purchased role licences (eve-ng.net's edition comparison,
its licensing model page, and the EVE-NG forum). The API accepted `"editor"` and stored admin, because Editor does not
exist on this licence. EVE-NG's API how-to still lists all three roles under `GET /api/list/roles`, so that list does
not show what the licence grants.

**Decision** (the owner, 2026-12-01: "Keep it as admin").

1. **`svc-design-lab` is an admin.** `eve/design-lab.yaml` records the licence (`edition: professional`, `roles:
   [admin]`, `admin_sessions: 2`), and `account.role` must be one of its roles; otherwise `ensure` stops before it
   sends anything. A separate account is still worth having: EVE-NG's logs and the lab owner column name it, its
   password rotates apart from `admin`'s, and it can be deleted without touching the owner's login. With a role licence
   later, `editor` (and the folder lock of decision 5) becomes possible: add the role to `licence.roles` and set
   `account.role`.
2. **EVE-NG cannot scope the account.** For design-lab's V-06, (b) is answered "allowed" without the manual stop check:
   an admin can stop and edit every lab, `/enterprise.unl` included, and attempting it on a lab someone depends on would
   prove nothing new. The probe says so. The scoping rests on design-lab's own path guard (it refuses any mutating call
   outside `/design-lab/`) and its dated waiver W-5 with the Claude Code deny rules for direct EVE-NG calls (its spec
   05). The decisions 4 and 5 above return only with a role licence.
3. **The role goes through a table, never as a bare string.** `roles` in `eve/design-lab.yaml` maps each role to the
   value the API takes and the label the UI shows, and is the one place to correct that encoding. Before it writes to
   EVE-NG, `ensure` checks that `GET /api/list/roles` has the value. It never PUTs a user whose role reads back as a
   value the table lacks.
4. **The read-back fail-safe stays.** After a create or PUT, the role is read back from the account's own `GET
   /api/auth` (the role EVE-NG enforces) and admin's `GET /api/users/<name>`. A view that shows anything but
   `account.role` gets the account deleted, and the run checks that it is gone. Demoting would need a PUT with the
   encoding that just failed. The password stays in Vault for the next run. If EVE-NG refuses the delete, the run says
   to delete the account in the web UI now. A view that cannot be read, usually a refused login, leaves the run
   unproven without deleting anything.
5. **2 concurrent admin sessions.** `svc-design-lab` takes an admin session whenever it is logged in. With the owner's
   web UI and an `eve/build.py` run, that is a third, which this licence may refuse. The script logs the account out
   after each read-back and after the probe. A refused login prints the limit. The probe prints any licence or session
   field `/api/status` names (none is documented). design-lab should log out after each lifecycle call, and not deploy
   while the owner works in the web UI or `eve/build.py` runs.

**For the account the 2026-12-01 run left:** it is an admin with its password in Vault, which is what this amendment
sets. The next `make eve-design-lab-account` reads `admin` back in both views and changes nothing; then `make
eve-design-lab-probe` gives design-lab its V-06 lines. `tests/test_design_lab_eve_account.py` runs that exact case
without a write, along with the fail-safe cases (another role read back after a create or PUT, a refused delete, a
value the table lacks, a refused login, an editor under a role licence).

**Applied, 2026-12-01: the account's authentication.** On the owner's runs that followed, EVE-NG refused
`svc-design-lab`'s login with "Authentication failed: invalid username/password (90014)", although every PUT of the
Vault password reported success. The web UI showed why: the API had created the account with external authentication
(the choices are Internal, Radius and Active Directory), so EVE-NG never checked the password the script set. The owner
switched it to Internal and pasted the Vault password; `make eve-design-lab-account` then proved the account (admin in
both views) without a write, and `make eve-design-lab-probe` ran. Admin's `GET /api/users/<name>` names the setting
`extauth` (`"internal"` on both `admin` and the account). So:

6. **`account.extauth: internal`** in `eve/design-lab.yaml`. `ensure` sends it on every create and PUT, PUTs an account
   that reads back with another value, and after a write reports one that still does, with the web-UI step, rather
   than deleting it: a wrong authentication breaks the login but grants nothing beyond the role. An EVE-NG that does
   not report `extauth` is not PUT on every run.
