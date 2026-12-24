# qbot: common tasks. Run `make` (or `make help`) to list them.
# Python lives in src/qbot (uv), the UI in web/ (npm). Nothing here installs system-wide.

SHELL := /bin/bash
.DEFAULT_GOAL := help

# Ports. The e2e server gets its own port so parallel worktrees don't clash.
QBOT_E2E_PORT     ?= 3199
QBOT_DEV_PORT     ?= 5173
QBOT_DEV_API_PORT ?= 3101
# `make dev` keeps its database apart from the service's (~/.local/share/qbot).
QBOT_DEV_DATA_DIR ?= $(CURDIR)/.dev-data
export QBOT_E2E_PORT QBOT_DEV_PORT QBOT_DEV_API_PORT

SERVICE_LABEL := gui/$(shell id -u)/local.qbot
SERVICE_LOG   := $(HOME)/Library/Logs/qbot/service.log

UV  := uv run --locked
NPM := npm --prefix web

##@ Setup

# Reinstall when a lockfile changes; otherwise these are no-ops.
PY_STAMP  := .venv/.make-deps-stamp
WEB_STAMP := web/node_modules/.make-deps-stamp

$(PY_STAMP): uv.lock pyproject.toml
	uv sync --locked
	@touch $@

$(WEB_STAMP): web/package-lock.json web/package.json
	$(NPM) ci
	cd web && npx playwright install chromium
	@touch $@

.PHONY: deps
deps: $(PY_STAMP) $(WEB_STAMP) ## Install Python and UI dependencies and Playwright's Chromium (from the lockfiles)

##@ Check

.PHONY: check
check: lint typecheck test e2e ## Everything CI runs: ruff, pyright, tsc, pytest, Vitest, Playwright

.PHONY: lint
lint: $(PY_STAMP) ## ruff lint and format check
	$(UV) ruff check .
	$(UV) ruff format --check .

.PHONY: format
format: $(PY_STAMP) ## Fix what ruff can, and format the Python code
	$(UV) ruff check --fix .
	$(UV) ruff format .

.PHONY: typecheck
typecheck: $(PY_STAMP) $(WEB_STAMP) ## pyright (strict) and tsc
	$(UV) pyright
	$(NPM) run typecheck

.PHONY: test
test: $(PY_STAMP) $(WEB_STAMP) ## pytest and Vitest
	$(UV) pytest
	$(NPM) test

.PHONY: web
web: $(WEB_STAMP) ## Build the UI into web/dist, which the app serves
	$(NPM) run build

.PHONY: e2e
e2e: $(PY_STAMP) web ## Playwright against the app on QBOT_E2E_PORT, serving the built UI
	$(NPM) run e2e

##@ The agent's image (needs Docker; tests never build or run it)

AGENT_IMAGE := qbot-agent

.PHONY: agent-image
agent-image: $(PY_STAMP) ## Build the agent's image (qbot-agent), labelled with the hash of its code
	docker build --file docker/agent.Dockerfile --tag $(AGENT_IMAGE) \
		--label qbot.agent-code=$$($(UV) python -m qbot.container.code_hash) .

.PHONY: agent-smoke
agent-smoke: $(PY_STAMP) ## One Task in the built image, through the gateway, against a fake model server
	$(UV) python tests/agent_smoke.py

##@ The Browser's image (needs Docker; default tests never build or run it)

BROWSER_IMAGE := qbot-browser

.PHONY: browser-image
browser-image: $(PY_STAMP) ## Build the Browser's image (qbot-browser), labelled with the hash of what it holds
	docker build --file docker/browser.Dockerfile --tag $(BROWSER_IMAGE) \
		--label qbot.browser-code=$$($(UV) python -m qbot.browser.container) .

.PHONY: browser-smoke
browser-smoke: $(PY_STAMP) ## Read a real public page in the built Browser image, through the app's proxy (needs agent-image too, for the relay)
	QBOT_BROWSER_CONTAINER_TEST=1 $(UV) pytest tests/test_browser_container.py -k real_container -v

##@ Hearing recordings (needs Docker and a Mac; default tests never build or run it)

HEARING_IMAGE := qbot-hearing

.PHONY: hearing
hearing: hearing-image ## Set up hearing, once: the image that opens recordings, and the transcriber with its models (about 3.7 GB)
	$(UV) python -m qbot.hearing.setup

.PHONY: hearing-image
hearing-image: $(PY_STAMP) ## Build the image that opens recordings (qbot-hearing), labelled with the hash of what it holds
	docker build --file docker/hearing.Dockerfile --tag $(HEARING_IMAGE) \
		--label qbot.hearing-code=$$($(UV) python -m qbot.hearing.container) .

.PHONY: hearing-smoke
hearing-smoke: $(PY_STAMP) ## Hear a Hebrew and an English recording the Mac's own voices speak (after make hearing)
	QBOT_HEARING_TEST=1 $(UV) pytest tests/test_hearing_real.py -v

##@ Run

.PHONY: dev
dev: $(PY_STAMP) $(WEB_STAMP) ## FastAPI with reload on QBOT_DEV_API_PORT (the agent in-process on the fake model), and Vite on QBOT_DEV_PORT proxying /api to it (open http://localhost:QBOT_DEV_PORT)
	@QBOT_PORT=$(QBOT_DEV_API_PORT) QBOT_UI_PORT=$(QBOT_DEV_PORT) QBOT_DATA_DIR=$(QBOT_DEV_DATA_DIR) QBOT_AGENT=fake \
		$(UV) uvicorn qbot.app:create_app --factory --reload --reload-dir src \
		--host 127.0.0.1 --port $(QBOT_DEV_API_PORT) & api=$$!; \
	trap 'kill $$api 2>/dev/null' EXIT; \
	$(NPM) run dev

##@ Service (the launchd agent local.qbot, on http://localhost:3100)

.PHONY: install-service
install-service: ## Build the UI, then write and load the launchd agent local.qbot (starts at login, restarts on exit)
	scripts/install-service.sh

.PHONY: restart
restart: ## Restart the service
	launchctl kickstart -k $(SERVICE_LABEL)

.PHONY: uninstall-service
uninstall-service: ## Stop and remove the launchd agent (keeps the data and logs)
	-launchctl bootout $(SERVICE_LABEL)
	rm -f $(HOME)/Library/LaunchAgents/local.qbot.plist

.PHONY: logs
logs: ## Follow the service's log
	tail -f "$(SERVICE_LOG)"

##@ Cutover (once)

# Where software-factory keeps the Assistant's data on this Mac. Read only; override to point
# elsewhere. qbot's own data folder is QBOT_DATA_DIR (~/.local/share/qbot), the service's.
SF_ASSISTANT_DIR ?= $(HOME)/.local/share/software-factory/assistant
SF_CHECKPOINT    ?= $(HOME)/.local/share/software-factory/state/foreman.json
SF_SKILLS_DIR    ?= $(HOME)/factory-brain/skills/assistant

.PHONY: import-from-software-factory
import-from-software-factory: $(PY_STAMP) ## Copy software-factory's Assistant data into qbot, once (DRY_RUN=1: only say what it would do)
	$(UV) python -m qbot.importer $(if $(DRY_RUN),--dry-run) \
		--assistant "$(SF_ASSISTANT_DIR)" --checkpoint "$(SF_CHECKPOINT)" --skills "$(SF_SKILLS_DIR)"

##@ Help

.PHONY: help
help: ## List the targets
	@awk 'BEGIN {FS = ":.*##"} /^##@/ {printf "\n%s\n", substr($$0, 5)} /^[a-zA-Z0-9_-]+:.*##/ {printf "  %-12s %s\n", $$1, $$2}' $(MAKEFILE_LIST)
