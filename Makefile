# Enterprise lab — one-word verbs.
# `make up` builds the lab in phase order; `make verify` runs every test in verify/.
# Every target fails loud: no silent fallbacks.

SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.DEFAULT_GOAL := help

# itential and flowai left the list with the dev stack they built since ADR 0063 (ADR 0089); production is platform-ha2.
PHASES := oob-network platform network-topology observability platform-ha2 config-secrets-code identity ddi containerlab firewall-track

.PHONY: help bootstrap lint test up verify mcp-access mcp-enrol mcp-wrap mcp-revoke mcp-check vault-mcp-tokens vault-mcp-setup platform-ha2-tools vault-dev vault vault-status vault-init vault-unseal vault-config vault-snapshot vault-revoke-root vault-admin-user vault-login vault-logout vault-cutover aws-key deploy-key edge-account edge-account-line knowledge-token knowledge-pull-token knowledge-mcp-secret netops-knowledge discover netbox-enrich tokens agents-push observability-refresh plan-oob plan-platform plan-platform-ha2 \
	netbox-token-dev clab-dev dev-stack dev-retired phase-itential phase-flowai prod-snapshot copilot-prod $(addprefix phase-,$(PHASES))

help: ## Show targets
	@grep -E '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-22s\033[0m %s\n", $$1, $$2}'

bootstrap: ## Install local tooling checks, .venv (pytest, pynetbox) + pre-commit hooks
	@for t in tofu ansible ansible-lint yamllint gitleaks pre-commit gh jq python3 helm kubectl cilium; do \
	  command -v $$t >/dev/null || { echo "MISSING: $$t (see README: Bootstrap)"; exit 1; }; done; [ -x /opt/homebrew/opt/helm@3/bin/helm ] || { echo "MISSING: helm@3 (brew install helm@3)"; exit 1; }; for t in true; do \
	  command -v $$t >/dev/null || { echo "MISSING: $$t (see README: Bootstrap)"; exit 1; }; done
	[ -d .venv ] || python3 -m venv .venv
	.venv/bin/pip install -q -r requirements-dev.txt
	ansible-galaxy collection install -r requirements.yml >/dev/null
	pre-commit install
	@echo "bootstrap OK"

test: ## Unit tests that need no lab access (ipam.yaml vs ip-plan.md, ...)
	.venv/bin/python -m pytest -q tests/

# Every lab-touching target loads .env into the environment (never committed).
define load_env
	set -a; . ./.env; set +a; export NETBOX_API=$$NETBOX_URL;
endef

# The dev stack's Platform plays run with the dev overlay and a NetBox token that can only read (ADR 0063):
# the dev Platform's adapter, integration and runner all receive NETBOX_TOKEN, and a prototype on dev must
# never be able to reserve or delete a production VLAN. Fails loud rather than falling back to the full token.
DEV := -e @playbooks/vars/itential-dev.yml
define load_env_dev
	$(load_env) [ -n "$${NETBOX_DEV_RO_TOKEN:-}" ] || { echo "NETBOX_DEV_RO_TOKEN missing: run make netbox-token-dev first"; exit 1; }; export NETBOX_TOKEN=$$NETBOX_DEV_RO_TOKEN;
endef

plan-oob: ## Phase 2: show what tofu would change (read-only)
	@$(load_env) cd tofu/oob && tofu init -input=false >/dev/null && tofu plan -input=false

plan-platform: ## Phase 3: show what tofu would change (read-only)
	@$(load_env) cd tofu/platform && tofu init -input=false >/dev/null && tofu plan -input=false

plan-platform-ha2: ## Phase 8: show what tofu would change for the production environment (read-only)
	@$(load_env) cd tofu/platform-ha2 && tofu init -input=false >/dev/null && tofu plan -input=false

# plan-itential and plan-clab went with tofu/itential and tofu/clab: their VMs were deleted (ADR 0089).

lint: ## Run every CI check locally
	pre-commit run --all-files

tokens: ## Anthropic spend of the last 7 days from the platform's session ledger against llm.budget (ADR 0049)
	verify/tokens.sh

netbox-enrich: ## NetBox enrichment derived from topology/enterprise.yaml (addresses, VRFs, racks, circuits, contexts; ADR 0048)
	$(load_env) cd ansible && ansible-playbook playbooks/netbox-enrich.yml

netbox-nxos: ## Mock Cisco NX-OS devices in NetBox only, for the Cisco NX-OS project's inventory workflow (STATE=absent to remove)
	$(load_env) cd ansible && ansible-playbook playbooks/netbox-nxos.yml $(if $(STATE),-e nxos_state=$(STATE))

# Monitoring is built in phase 7 and sizes itself from NetBox, so anything registered after that is
# invisible to it until this runs (ADR 0057). Idempotent. Deliberately NOT observability-devices.yml:
# those are governed pushes that raise a Work Center card per device and need a person.
observability-refresh: ## Make Prometheus catch up with the devices NetBox now holds (ADR 0057)
	$(load_env) cd ansible && ansible-playbook playbooks/observability.yml
	$(load_env) cd ansible && ansible-playbook -i inventory/netbox.yml -i inventory/phase2.yml playbooks/observability-hosts.yml

discover: ## Phase 0: read-only inventory of Proxmox, EVE-NG, NetBox (writes verify/results/)
	verify/discover.sh

up: $(addprefix phase-,$(PHASES)) ## Bring the whole lab up in phase order (stops at first failure)

verify: ## Run every verification test in verify/ and record results
	verify/run.sh

# Phase 2. Order matters: the host play mints the API token that tofu needs; tofu builds
# oob-gw before its guest play; NetBox is seeded before anything reads it (ADR 0002).
phase-oob-network: ## Phase 2: host prep -> tofu apply -> oob-gw -> EVE pnet1 -> NetBox OOB/seed/token -> EVE password -> verify
	$(load_env) cd ansible && ansible-playbook playbooks/pve-host-prep.yml
	$(load_env) cd tofu/oob && tofu init -input=false >/dev/null && tofu apply -input=false -auto-approve
	$(load_env) cd ansible && ansible-playbook playbooks/oob-gw.yml
	$(load_env) cd ansible && ansible-playbook playbooks/eve-oob.yml
	$(load_env) cd ansible && ansible-playbook playbooks/netbox-oob.yml
	$(load_env) cd ansible && ansible-playbook playbooks/netbox-seed.yml
	$(load_env) cd ansible && ansible-playbook playbooks/netbox-token.yml
	$(load_env) cd ansible && ansible-playbook playbooks/eve-password.yml
	verify/run.sh

# Phase 3. NetBox registration first (inventory source), then VMs, then the cluster, then the workloads.
phase-platform: ## Phase 3: NetBox VMs -> tofu apply -> k3s cluster -> Cilium/MetalLB/Longhorn/cert-manager/CNPG -> verify
	$(load_env) cd ansible && ansible-playbook playbooks/netbox-vms.yml
	$(load_env) cd tofu/platform && tofu init -input=false >/dev/null && tofu apply -input=false -auto-approve
	$(load_env) cd ansible && ansible-playbook -i inventory/netbox.yml playbooks/k3s-cluster.yml
	$(load_env) cd ansible && ansible-playbook playbooks/k8s-platform.yml
	verify/run.sh

# Phase 4 (PID S3, ADR 0034). NetBox receives the topology before EVE-NG is built (ADR 0002); `plan`
# fails loud on an image missing from EVE-NG (C8000v/vEOS folders per ADR 0032/0033, the Ubuntu golden
# image per docs/manual-steps.md step 15, Windows 11 from the one-time `images/fetch.sh microsoft` +
# `images/build-win11.sh`, which imports itself). `apply` is idempotent and uploads the startup configs;
# `export` writes topology/generated/eve-nodes.yaml, the MAC table the oob-gw DHCP reservations render;
# the endpoint play waits for the guests to boot. `eve/build.py push-configs` wipes and restarts nodes,
# so it is a deliberate re-push after a topology/configs change, never part of `make up`. Add `--waves`
# to `start` once lab.firewalls is true (PA-VM boot storm, PID E3).
phase-network-topology: ## Phase 4: NetBox topology -> EVE-NG plan/apply -> start -> node MAC export -> oob-gw DHCP reservations -> Linux endpoints -> verify
	$(load_env) cd ansible && ansible-playbook playbooks/netbox-topology.yml
	$(load_env) cd ansible && ansible-playbook playbooks/netbox-enrich.yml
	$(load_env) .venv/bin/python eve/build.py plan
	$(load_env) .venv/bin/python eve/build.py apply
	$(load_env) .venv/bin/python eve/build.py start
	$(load_env) .venv/bin/python eve/build.py export
	$(load_env) cd ansible && ansible-playbook playbooks/oob-gw.yml
	$(load_env) cd ansible && ansible-playbook -i inventory/netbox.yml playbooks/lab-endpoints.yml
	verify/run.sh

# The skills eval suite's scratch lab (ADR 0084): three C8000v in their own EVE-NG lab (topology/skills-lab.yaml), on
# memory lent from the Palo Alto reservation while lab.firewalls is false (docs/resource-budget.md 3a). Lab-only:
# nothing in production depends on it, it is not in NetBox's device records, and the eval runner restores each router
# to bootflash:baseline.cfg before every run. Up builds and starts it (generating the scratch passwords into .env
# once); devices creates the read accounts and NACM read rules, prints the pins and captures the baseline; down
# deletes it; creds copies the eval credentials into an untracked .env outside this repository (DEST=...).
.PHONY: skills-lab-up skills-lab-devices skills-lab-down skills-lab-creds
skills-lab-up: ## Skills eval scratch lab: passwords into .env if missing -> EVE-NG plan/apply/start -> node export (ADR 0084)
	.venv/bin/python scripts/skills-lab-device.py ensure-secrets
	$(load_env) .venv/bin/python eve/build.py --topology topology/skills-lab.yaml plan
	$(load_env) .venv/bin/python eve/build.py --topology topology/skills-lab.yaml apply
	$(load_env) .venv/bin/python eve/build.py --topology topology/skills-lab.yaml start
	$(load_env) .venv/bin/python eve/build.py --topology topology/skills-lab.yaml export

skills-lab-devices: ## Skills eval scratch lab: read accounts, NACM read rules, certificate pins, OSPF baseline, baseline capture (ADR 0084)
	$(load_env) cd ansible && ansible-playbook playbooks/skills-lab-devices.yml

skills-lab-down: ## Skills eval scratch lab: delete it from EVE-NG (the enterprise lab is refused by the builder)
	$(load_env) .venv/bin/python eve/build.py --topology topology/skills-lab.yaml delete --yes

# ADR 0093: the separate design-lab project's EVE-NG account (eve/design-lab.yaml). Its password lives only in
# production's Vault (make vault-login first); ensure is idempotent and ROTATE=1 replaces the password. The probe is
# read only (an allowlist of read endpoints, checked before anything is sent) and prints design-lab's V-06 evidence.
.PHONY: eve-design-lab-account eve-design-lab-probe
eve-design-lab-account: ## design-lab's EVE-NG account svc-design-lab and its folder; password made in memory, only in Vault (ROTATE=1 replaces it)
	$(load_env) .venv/bin/python scripts/eve-design-lab-account.py ensure $(if $(ROTATE),--rotate,)

eve-design-lab-probe: ## design-lab's V-06 gate, read only: what svc-design-lab sees of other users' labs and running nodes
	$(load_env) .venv/bin/python scripts/eve-design-lab-account.py probe

skills-lab-creds: ## Skills eval scratch lab: the eval credentials into DEST=<untracked .env outside this repo>, never printed
	@test -n "$(DEST)" || { echo "usage: make skills-lab-creds DEST=<path to an untracked .env outside this repository>"; exit 2; }
	$(load_env) .venv/bin/python scripts/skills-lab-device.py creds "$(DEST)"

# Phase 5. NetBox registration first (inventory source), then the VM, then the images (staged on the host;
# a missing one needs `aws sso login --profile itential-ecr`), then the stack, adapters and workflows.
# RETIRED (ADR 0089): the dev stack's VMs were deleted on 2026-12-01 and production is the only Platform. Every dev
# target below refuses through dev-retired; the recipes stay as the record until a later PR removes the overlay.
# Since ADR 0063 this is the dev stack (itential-dev, .65): every Platform play carries $(DEV) and the
# read-only NetBox token. It verified with verify-dev (deleted by ADR 0089), never verify/run.sh - that suite targets
# production and its S4.4 writes NetBox and EVE-NG devices.
# The prerequisites are Make targets, not recipe lines, so `make up` builds them first: every dev Platform play
# needs NETBOX_DEV_RO_TOKEN (load_env_dev) and the dev inventory names the running clab nodes. Both are idempotent.
phase-itential: dev-retired netbox-token-dev clab-dev ## RETIRED (ADR 0089): Phase 5, the dev stack (ADR 0063)
	$(load_env) cd ansible && ansible-playbook playbooks/netbox-vms.yml
	@# tofu/itential, which created VM 205 here, was deleted with the VM (ADR 0089)
	$(load_env) cd ansible && ansible-playbook playbooks/oob-gw.yml --tags dns
	$(load_env_dev) cd ansible && ansible-playbook -i inventory/netbox.yml $(DEV) playbooks/itential-host.yml
	images/fetch.sh itential
	images/fetch.sh itential-load
	$(load_env_dev) cd ansible && ansible-playbook -i inventory/netbox.yml $(DEV) playbooks/itential.yml

# Phase 6 (PID S4c + S4d): after itential.yml re-imports the workflows, platform.yml wires Configuration
# Manager (Golden Config, compliance, device groups; more elements as they land) and flowai.yml re-resolves
# the agents' tool references (ADR 0038 rule). Order matters: itential -> platform -> flowai.
phase-flowai: dev-retired ## RETIRED (ADR 0089): Phase 6 on the dev stack (ADR 0063)
	$(load_env_dev) cd ansible && ansible-playbook -i inventory/netbox.yml $(DEV) playbooks/itential.yml
	$(load_env_dev) cd ansible && ansible-playbook -i inventory/netbox.yml $(DEV) playbooks/platform.yml
	$(load_env_dev) cd ansible && ansible-playbook -i inventory/netbox.yml $(DEV) playbooks/flowai.yml

vault-dev: dev-retired ## RETIRED (ADR 0089): the dev tier's own Vault on itential-dev (ADR 0065)
	$(load_env_dev) cd ansible && ansible-playbook -i inventory/netbox.yml $(DEV) playbooks/vault-dev.yml

# Phase 9a step 3 (ADR 0065): production's Vault on k3s. `make vault` installs it and never unseals it; the owner
# initialises it once in their own terminal (`make vault-init`: nothing printed, the key and root token land in a
# mode-600 file outside the repo) and unseals it after every pod restart (`make vault-unseal` asks for the key).
vault: ## Phase 9a: production's Vault on k3s (VIP from itential/versions.yaml, lab-CA TLS, Raft on Longhorn); never unseals
	$(load_env) cd ansible && ansible-playbook playbooks/vault.yml

vault-status: ## Production Vault: initialised / sealed / version (nothing secret)
	scripts/vault-prod.sh status

vault-init: ## Production Vault, once, in YOUR terminal: one unseal key + root token to a mode-600 file outside the repo
	scripts/vault-prod.sh init

vault-unseal: ## Production Vault: asks for the unseal key without echoing it (FROM_FILE=1 reads the init file)
	FROM_FILE=$(FROM_FILE) scripts/vault-prod.sh unseal

# The token: VAULT_TOKEN if set, else the owner's administrator login (make vault-login), else the play falls back
# to the init file's root token (first configuration only; the root token is revoked since ADR 0065 step 5).
VAULT_ADMIN_FILE ?= $(HOME)/.config/itential-enterprise-lab/vault-admin-token
vault-config: ## Production Vault: KV, AppRoles bound to their hosts (read-only readers, the PSK writer), seeds from .env; proves each host can log in and this Mac cannot
	@if [ -z "$${VAULT_TOKEN:-}" ] && [ -s $(VAULT_ADMIN_FILE) ]; then scripts/vault-prod.sh renew; fi
	$(load_env) if [ -z "$${VAULT_TOKEN:-}" ] && [ -s $(VAULT_ADMIN_FILE) ]; then export VAULT_TOKEN=$$(tr -d '\n' < $(VAULT_ADMIN_FILE)); fi; \
	  cd ansible && ansible-playbook -i inventory/netbox.yml playbooks/vault-prod-config.yml
	scripts/vault-prod.sh snapshot

vault-mcp-tokens: ## Production Vault, the MCP server's part only (ADR 0083): client roles and policy; the identity provider when the token may
	@if [ -z "$${VAULT_TOKEN:-}" ] && [ -s $(VAULT_ADMIN_FILE) ]; then scripts/vault-prod.sh renew; fi
	$(load_env) if [ -z "$${VAULT_TOKEN:-}" ] && [ -s $(VAULT_ADMIN_FILE) ]; then export VAULT_TOKEN=$$(tr -d '\n' < $(VAULT_ADMIN_FILE)); fi; \
	  cd ansible && ansible-playbook -i inventory/netbox.yml playbooks/vault-prod-config.yml --tags mcp-tokens
	scripts/vault-prod.sh snapshot

# ADR 0092: the separate design-lab project's Vault access - one policy over lab/design-lab/ (its _platform/ branch
# read-only) and one AppRole per client Mac, proven from this Mac. Then each Mac the owner chooses is enrolled with
# design-lab-enrol (on that Mac) or design-lab-wrap + scripts/design-lab-client.sh unwrap (the MCP pattern, ADR 0083).
.PHONY: vault-design-lab design-lab-enrol design-lab-wrap design-lab-revoke design-lab-check
vault-design-lab: ## Production Vault, design-lab's part only (ADR 0092): its policy and one AppRole per client Mac, proven from here
	@if [ -z "$${VAULT_TOKEN:-}" ] && [ -s $(VAULT_ADMIN_FILE) ]; then scripts/vault-prod.sh renew; fi
	$(load_env) if [ -z "$${VAULT_TOKEN:-}" ] && [ -s $(VAULT_ADMIN_FILE) ]; then export VAULT_TOKEN=$$(tr -d '\n' < $(VAULT_ADMIN_FILE)); fi; \
	  cd ansible && ansible-playbook -i inventory/netbox.yml playbooks/vault-prod-config.yml --tags design-lab
	scripts/vault-prod.sh snapshot

vault-mcp-setup: ## Production Vault, ONCE (ADR 0083 amendment 2026-10-31): the MCP part plus a temporary setup role that writes the identity provider, then is removed
	@if [ -z "$${VAULT_TOKEN:-}" ] && [ -s $(VAULT_ADMIN_FILE) ]; then scripts/vault-prod.sh renew; fi
	$(load_env) if [ -z "$${VAULT_TOKEN:-}" ] && [ -s $(VAULT_ADMIN_FILE) ]; then export VAULT_TOKEN=$$(tr -d '\n' < $(VAULT_ADMIN_FILE)); fi; \
	  cd ansible && ansible-playbook -i inventory/netbox.yml playbooks/vault-prod-config.yml --tags mcp-tokens -e mcp_setup_role=true
	scripts/vault-prod.sh snapshot

vault-snapshot: ## Production Vault: a Raft snapshot to ~/Backups/itential-enterprise-lab/vault (mode 600, outside the repo)
	scripts/vault-prod.sh snapshot

vault-admin-user: ## Production Vault, once, in YOUR terminal: set the administrator login's password (root token from the init file)
	scripts/vault-prod.sh admin-user

vault-login: ## Production Vault, in YOUR terminal: log in as the administrator; a short-lived token to a mode-600 file outside the repo
	scripts/vault-prod.sh login

vault-renew: ## Production Vault: renew the administrator token (another hour, up to its maximum lifetime); says how long it has left
	scripts/vault-prod.sh renew

vault-logout: ## Production Vault: revoke the administrator token and delete its file
	scripts/vault-prod.sh logout

# ADR 0068 decision 3: every AWS secret only in Vault. The owner's IAM admin credentials create the key of
# itential-terraform and one pipe hands it to the tier's Vault; it is never shown, never in a file, never in .env.
aws-key: ## AWS VPN, OWNER, in YOUR terminal: a new itential-terraform access key straight into TIER=dev|prod's Vault at lab/aws/terraform
	scripts/aws-key-to-vault.sh $(TIER)

# ADR 0068 decision 9: the Gateway's read-only deploy key for cloud-devops-pipeline, made in memory, the private half
# only in the tier's Vault, the public half on GitHub (gh as you). Idempotent: refuses when one already exists.
deploy-key: ## AWS VPN: a read-only deploy key for cloud-devops-pipeline, private half straight into TIER=dev|prod's Vault
	.venv/bin/python scripts/deploy-key-to-vault.py $(TIER)

# twin-key (the clab AWS twin's tunnel key, dev Vault only) left with clab-rtr1 (ADR 0089).

# ADR 0068 step 10: the time-boxed account dc1-wan01's window uses. Run edge-account BEFORE the dev converge that binds
# its alias (the converge refuses otherwise); edge-account-line in the window: the router gets the type-9 hash only.
edge-account: ## AWS VPN: dc1-wan01's account password, made in memory, straight into TIER=dev|prod's Vault
	.venv/bin/python scripts/edge-account-to-vault.py $(TIER)

edge-account-line: ## AWS VPN: the router's account line for TIER=dev|prod's password, type-9 hash only, onto the clipboard
	.venv/bin/python scripts/edge-account-to-vault.py $(TIER) --line

# ADR 0074: netops-knowledge on k3s. Its two secrets live only in production's Vault (make vault-login first): the
# bearer token FlowMCP sends (made in memory; ROTATE=1 replaces it, every 90 days) and a read:packages GitHub token for
# the private image (pasted, no echo). Then `make netops-knowledge` verifies the image's signature and deploys it.
# FlowMCP's header cannot read Vault on Gateway 5.5.2, so `make knowledge-mcp-secret` copies the token into the Gateway's
# encrypted local secret (ADR 0074 amendment); a rotation runs knowledge-token ROTATE=1, netops-knowledge,
# knowledge-mcp-secret, then the Gateway play with -e nk_reregister=true.
knowledge-token: ## netops-knowledge: the FlowMCP bearer token, made in memory, straight into production's Vault (ROTATE=1 replaces it)
	.venv/bin/python scripts/knowledge-secrets-to-vault.py token $(if $(ROTATE),--rotate,)

knowledge-pull-token: ## netops-knowledge: paste a read:packages GitHub token (no echo) into production's Vault for the image pull
	.venv/bin/python scripts/knowledge-secrets-to-vault.py pull-token

knowledge-mcp-secret: ## netops-knowledge: copy the token from Vault into the Gateway's encrypted local secret FlowMCP's header uses (YOUR terminal: iagctl's login is interactive)
	scripts/knowledge-mcp-secret.sh

netops-knowledge: ## netops-knowledge: verify the pinned image's signature, then deploy it to k3s (needs VAULT_TOKEN)
	$(load_env) cd ansible && ansible-playbook playbooks/netops-knowledge.yml

# ADR 0083 decision 5: each machine's login to production's MCP server (scripts/mcp-client.sh; NAME is a hostname in
# topology/ipam.yaml home_lan.mcp_clients). enrol and revoke use the owner's administrator login (make vault-login);
# wrap prints a single-use wrapping token, so it runs in YOUR terminal, never through a transcript.
mcp-enrol: ## MCP login, on machine NAME itself: a new secret ID into this Keychain, older ones destroyed (needs make vault-login)
	@test -n "$(NAME)" || { echo "usage: make mcp-enrol NAME=<hostname in home_lan.mcp_clients>"; exit 1; }
	scripts/mcp-client.sh enrol $(NAME)

mcp-wrap: ## MCP login, in YOUR terminal: a single-use wrapping token for machine NAME; unwrap it there (scripts/mcp-client.sh unwrap)
	@test -n "$(NAME)" || { echo "usage: make mcp-wrap NAME=<hostname in home_lan.mcp_clients>"; exit 1; }
	scripts/mcp-client.sh wrap $(NAME)

mcp-revoke: ## MCP login: destroy every secret ID of machine NAME, which then cannot log in (needs make vault-login)
	@test -n "$(NAME)" || { echo "usage: make mcp-revoke NAME=<hostname in home_lan.mcp_clients>"; exit 1; }
	scripts/mcp-client.sh revoke $(NAME)

design-lab-enrol: ## design-lab's Vault login, on machine NAME itself: a new secret ID into this Keychain, older ones destroyed (needs make vault-login)
	@test -n "$(NAME)" || { echo "usage: make design-lab-enrol NAME=<hostname in vault.design_lab.clients>"; exit 1; }
	scripts/design-lab-client.sh enrol $(NAME)

design-lab-wrap: ## design-lab's Vault login, in YOUR terminal: a single-use wrapping token for machine NAME; unwrap it there
	@test -n "$(NAME)" || { echo "usage: make design-lab-wrap NAME=<hostname in vault.design_lab.clients>"; exit 1; }
	scripts/design-lab-client.sh wrap $(NAME)

design-lab-revoke: ## design-lab's Vault login: destroy every secret ID of machine NAME, which then cannot log in (needs make vault-login)
	@test -n "$(NAME)" || { echo "usage: make design-lab-revoke NAME=<hostname in vault.design_lab.clients>"; exit 1; }
	scripts/design-lab-client.sh revoke $(NAME)

design-lab-check: ## design-lab's Vault login from this machine: log in and show its policies, lifetime and paths (never a secret)
	scripts/design-lab-client.sh check

mcp-check: ## MCP login from this machine: take a token and show its issuer, audience and lifetime (never the token)
	scripts/mcp-client.sh check

vault-revoke-root: ## Production Vault: revoke the root token - refuses unless the administrator login has been proven (make vault-login)
	scripts/vault-prod.sh revoke-root

# Phase 9a step 5 (ADR 0065): production reads its credentials from Vault. Needs the owner's administrator login
# (make vault-login, in their own terminal): the token issues the Platform's and the Gateway's secret IDs and is read
# from its file, never printed. Order matters: the Platform's own Vault client, then the Gateway's provider, then the
# replay that swaps every credential for a reference. The Platform on iap-01 and the Gateway restart on the way.
# Roll back: the same three plays with -e vault_enabled=false (.env stays the source of the credentials, ADR 0065).
vault-cutover: ## Phase 9a step 5: the Platform and the Gateway read their credentials from Vault (needs make vault-login)
	@test -s $(VAULT_ADMIN_FILE) || { echo "log in as the administrator first: make vault-login (in your own terminal)"; exit 1; }
	scripts/vault-prod.sh renew
	$(MAKE) prod-snapshot MODE=save
	$(load_env) export VAULT_TOKEN=$$(tr -d '\n' < $(VAULT_ADMIN_FILE)); cd ansible \
	  && ansible-playbook -i inventory/netbox.yml playbooks/platform-ha2-platform.yml \
	  && ansible-playbook -i inventory/netbox.yml playbooks/platform-ha2-gateway.yml \
	  && ansible-playbook -i inventory/netbox.yml -e @playbooks/vars/itential-prod.yml playbooks/platform-ha2-replay.yml
	verify/test-09a-vault.sh
	scripts/vault-prod.sh snapshot

# ADR 0063: the Copilot sandbox, RETIRED by ADR 0089 (VMs deleted 2026-12-01). Each target refuses before its first
# recipe line, so nothing builds a dev stack again by accident; the recipes are the dormant record until a later PR
# removes them with the dev overlay.
dev-retired:
	@echo "The dev stack (itential-dev, clab) is retired: ADR 0089. Production is the only Platform." >&2; exit 1

# Order matters: the read-only NetBox token before any dev Platform play, the Containerlab devices before the dev
# inventory that names them. prod-snapshot MODE=save before and MODE=compare after was the proof that none of it
# reached production.
netbox-token-dev: dev-retired ## RETIRED (ADR 0089): the dev stack's view-only NetBox token (ADR 0063)
	$(load_env) cd ansible && ansible-playbook playbooks/netbox-token-dev.yml

clab-dev: dev-retired ## RETIRED (ADR 0089): the Containerlab VM and the dev topology (ADR 0063)
	$(load_env) cd ansible && ansible-playbook playbooks/netbox-vms.yml
	@# tofu/clab, which created VM 230 here, was deleted with the VM (ADR 0089)
	$(load_env) cd ansible && ansible-playbook playbooks/oob-gw.yml --tags routes
	images/fetch.sh c8000v
	images/fetch.sh veos
	$(load_env) cd ansible && ansible-playbook -i inventory/netbox.yml playbooks/clab-host.yml
	images/fetch.sh clab-load
	$(load_env) cd ansible && ansible-playbook -i inventory/netbox.yml playbooks/clab-host.yml
	$(load_env) cd ansible && ansible-playbook -i inventory/netbox.yml playbooks/clab-dev.yml

# verify-dev and its four scripts (test-05b, -09a-vault-dev, -12a, -16-netclaw-dev) were deleted by ADR 0089.
dev-stack: dev-retired phase-itential phase-flowai ## RETIRED (ADR 0089): the whole dev stack (ADR 0063)

# ALLOW=path is the compare allowlist: without it a compare after `make copilot-prod` always fails (the allowlist comes
# from itential/copilot/roles.yaml; test-05b S12.8 derived it until ADR 0089 deleted the script). prod-snapshot.py
# also passes with an empty section (a renamed endpoint answers an empty list), so snapshot-sanity.py then refuses
# the fingerprint just written.
prod-snapshot: ## GET-only fingerprint of production: MODE=save before a change, MODE=compare [ALLOW=path] after (ADR 0063, 0070)
	@[ "$(MODE)" = save ] || [ "$(MODE)" = compare ] || { echo "MODE=save or MODE=compare"; exit 1; }
	@[ -z "$(ALLOW)" ] || [ "$(MODE)" = compare ] || { echo "ALLOW applies to MODE=compare only"; exit 1; }
	$(load_env) .venv/bin/python verify/prod-snapshot.py --$(MODE)$(if $(ALLOW), --allow $(ALLOW),)
	.venv/bin/python verify/snapshot-sanity.py

# The one production-side step of ADR 0063, run on its own and only with the owner's approval: svc-copilot
# and the copilot-readonly group with its read roles. Additive; touches no existing group or role.
copilot-prod: ## svc-copilot on production: LDAP user, 3 custom read roles, copilot-readonly group (ADR 0063)
	$(load_env) cd ansible && ansible-playbook -i inventory/netbox.yml playbooks/copilot-access.yml

# ADR 0083: the account production's MCP server logs in as. RECREATE_INVENTORIES=1 also deletes the lab inventories that
# lack its group (6.6.0 cannot add one in place); run the replay straight after, which recreates them (runbook 08).
platform-ha2-tools: ## The production tools VM alone: MCP server, directory, Batfish and their allowlists (ADR 0083)
	$(load_env) cd ansible && ansible-playbook -i inventory/netbox.yml playbooks/platform-ha2-tools.yml

mcp-access: ## svc-mcp on production: LDAP user, mcp-builders group, its access (RECREATE_INVENTORIES=1, then replay)
	$(load_env) cd ansible && ansible-playbook -i inventory/netbox.yml playbooks/mcp-access.yml $(if $(RECREATE_INVENTORIES),-e mcp_recreate_inventories=true,)

# control-plane Studio B0 (its PID Amendment v3.1): svc-studio, the account Studio pick builds log in as
.PHONY: studio-access studio-vault studio-vault-role studio-disable studio-enable studio-login-check studio-role-check studio-gate-cert
studio-access: ## svc-studio on production: builder without administration, studio-builders on the lab's objects; password to a 600 file outside the repo (RECREATE_INVENTORIES=1, then replay)
	$(load_env) cd ansible && ansible-playbook -i inventory/netbox.yml playbooks/studio-access.yml $(if $(RECREATE_INVENTORIES),-e studio_recreate_inventories=true,)

studio-vault: ## svc-studio's password into production's Vault + AppRole studio-proxy (make vault-login first; ROTATE=1)
	@if [ -z "$${VAULT_TOKEN:-}" ] && [ -s $(VAULT_ADMIN_FILE) ]; then scripts/vault-prod.sh renew; fi
	.venv/bin/python scripts/studio-to-vault.py $(if $(ROTATE),--rotate,)

studio-vault-role: ## Re-apply policy + AppRole studio-proxy to the password already in Vault, then prove it (make vault-login first)
	@if [ -z "$${VAULT_TOKEN:-}" ] && [ -s $(VAULT_ADMIN_FILE) ]; then scripts/vault-prod.sh renew; fi
	.venv/bin/python scripts/studio-to-vault.py --role

studio-disable: ## svc-studio OFF: account inactive, sessions ended, studio-builders roles emptied (Vault/AppRole kept)
	$(load_env) cd ansible && ansible-playbook -i inventory/netbox.yml playbooks/studio-state.yml -e studio_state=disabled

studio-enable: ## svc-studio ON again: account active + roles back via studio-access (new password: then vault-login, studio-vault ROTATE=1)
	$(load_env) cd ansible && ansible-playbook -i inventory/netbox.yml playbooks/studio-state.yml -e studio_state=enabled
	$(MAKE) studio-access

studio-login-check: ## Does svc-studio's stored password log in? Status only (make vault-login first)
	@if [ -z "$${VAULT_TOKEN:-}" ] && [ -s $(VAULT_ADMIN_FILE) ]; then scripts/vault-prod.sh renew; fi
	.venv/bin/python scripts/studio-to-vault.py --login-check

studio-role-check: ## Is svc-studio a builder without administration that sees Gateway5? Its own whoami + safe refusal probes (make vault-login first)
	@if [ -z "$${VAULT_TOKEN:-}" ] && [ -s $(VAULT_ADMIN_FILE) ]; then scripts/vault-prod.sh renew; fi
	.venv/bin/python scripts/studio-to-vault.py --role-check

studio-gate-cert: ## The Studio write gate certificate (studio-gate.lab.internal, 90 days) from lab-ca; PEMs to a 600 folder outside the repo for the gate install
	cd ansible && ansible-playbook -i localhost, playbooks/studio-gate-cert.yml

# A prompt-only change: PATCH prompt.instructions on agents that already exist, touching no tool
# binding (itential/agents/push.py). `make phase-flowai` is still the path after a workflow import,
# because a re-imported workflow gets a new uuid and the tool references have to be re-resolved.
agents-push: ## Push itential/agents/*.yaml prompts to the Platform (CHECK=1 to diff only)
	$(load_env) .venv/bin/python itential/agents/push.py $(if $(CHECK),--check,) $(AGENT)

# ADR 0086: the cloud Platform reads from the repo. Builds Agent Project import bundles from itential/agents/*.yaml for the
# Platform's "Import Agent Project" (the local-model twins are skipped, tools the target lacks are listed). WORKFLOWS is a
# JSON {workflow name: uuid} read from the target Platform and never committed; RENAME is project=newname.
cloud-agents: ## Build cloud import bundles in build/cloud-bundles (WORKFLOWS=file.json RENAME=lab-netops=lab-netops-cloud)
	python3 itential/agents/cloud_bundle.py $(if $(WORKFLOWS),--workflows $(WORKFLOWS),) $(if $(RENAME),--rename $(RENAME),)

# Phase 7 (PID S7, ADR 0051; no Zabbix since ADR 0071). The stack on k3s, syslog forwarding on every Ubuntu machine
# (NetBox inventory for the VMs and EVE-NG endpoints, phase2.yml for the two pre-existing machines), then the
# governed device pushes (one Push Configuration with Approval job per router/switch; the owner approves the Work Center cards).
phase-observability: ## Phase 7: NetBox seed (phase labels, released addresses) -> resolver aliases -> stack -> syslog forwarding on every Ubuntu machine -> device pushes (approvals) -> verify
	$(load_env) cd ansible && ansible-playbook playbooks/netbox-seed.yml
	$(load_env) cd ansible && ansible-playbook playbooks/oob-gw.yml --tags dns
	$(load_env) cd ansible && ansible-playbook playbooks/observability.yml
	$(load_env) cd ansible && ansible-playbook -i inventory/netbox.yml -i inventory/phase2.yml playbooks/observability-hosts.yml
	$(load_env) cd ansible && ansible-playbook playbooks/observability-devices.yml
	verify/run.sh

# Phase 8 (PID S11, ADR 0053): the production Itential environment in Itential's HA2 shape. NetBox first
# (the inventory source), then the VMs, then the Docker hosts, then the databases, then the Platform nodes and
# the load balancer, then Gateway 5 and the tools VM. The cut-over (itential.lab.internal -> iap-lb) and the
# retirement of VM 205 are separate owner-approved steps, not part of this target.
phase-platform-ha2: ## Phase 8: NetBox VMs -> tofu apply -> Docker hosts -> MongoDB replica set -> Redis + Sentinel -> Platform nodes + nginx -> tools + directory -> the administrator -> Gateway 5 -> verify
	$(load_env) cd ansible && ansible-playbook playbooks/netbox-seed.yml
	$(load_env) cd ansible && ansible-playbook playbooks/netbox-vms.yml
	$(load_env) cd tofu/platform-ha2 && tofu init -input=false >/dev/null && tofu apply -input=false -auto-approve
	$(load_env) cd ansible && ansible-playbook playbooks/oob-gw.yml --tags dns
	$(load_env) cd ansible && ansible-playbook -i inventory/netbox.yml playbooks/platform-ha2-hosts.yml
	images/fetch.sh itential-load-ha2
	$(load_env) cd ansible && ansible-playbook -i inventory/netbox.yml playbooks/platform-ha2-mongodb.yml
	$(load_env) cd ansible && ansible-playbook -i inventory/netbox.yml playbooks/platform-ha2-redis.yml
	$(load_env) cd ansible && ansible-playbook -i inventory/netbox.yml playbooks/platform-ha2-platform.yml
	$(load_env) cd ansible && ansible-playbook -i inventory/netbox.yml playbooks/platform-ha2-tools.yml
	$(load_env) cd ansible && ansible-playbook -i inventory/netbox.yml playbooks/platform-ha2-identity.yml
	$(load_env) cd ansible && ansible-playbook -i inventory/netbox.yml playbooks/platform-ha2-gateway.yml
	$(MAKE) observability-refresh
	verify/run.sh

# Phase 8, S11.5 (ADR 0055): the phase 5-7 assets replayed onto production from the shared task files. The
# overlay selects the production target, the local administrator, the API role re-sync and tools-01's Ollama;
# without it the same plays run against the dev-stack. Idempotent: re-run it right before the cut-over.
replay-platform-ha2: ## Phase 8 S11.5: replay every phase 5-7 Platform asset onto the production environment
	$(load_env) cd ansible && ansible-playbook -i inventory/netbox.yml -e @playbooks/vars/itential-prod.yml playbooks/platform-ha2-replay.yml
	verify/run.sh

# Later phases are wired in as each lands. Until then they fail loud.
$(addprefix phase-,$(filter-out oob-network platform network-topology itential flowai observability platform-ha2,$(PHASES))):
	@echo "phase '$@' is not implemented yet (see docs/PID.md delivery plan)"; exit 1
