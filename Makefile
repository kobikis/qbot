# qbot: common tasks. Run `make` (or `make help`) to list them.
# Python lives in src/qbot (uv), the UI in web/ (npm). Nothing here installs system-wide.

SHELL := /bin/bash
.DEFAULT_GOAL := help

# Ports. The e2e server gets its own port so parallel worktrees don't clash.
QBOT_E2E_PORT     ?= 3199
QBOT_DEV_PORT     ?= 5173
QBOT_DEV_API_PORT ?= 3101
export QBOT_E2E_PORT QBOT_DEV_PORT QBOT_DEV_API_PORT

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

##@ Run

.PHONY: dev
dev: $(PY_STAMP) $(WEB_STAMP) ## FastAPI with reload on QBOT_DEV_API_PORT, and Vite on QBOT_DEV_PORT proxying /api to it
	@$(UV) uvicorn qbot.app:create_app --factory --reload --reload-dir src \
		--host 127.0.0.1 --port $(QBOT_DEV_API_PORT) & api=$$!; \
	trap 'kill $$api 2>/dev/null' EXIT; \
	$(NPM) run dev

##@ Help

.PHONY: help
help: ## List the targets
	@awk 'BEGIN {FS = ":.*##"} /^##@/ {printf "\n%s\n", substr($$0, 5)} /^[a-zA-Z0-9_-]+:.*##/ {printf "  %-12s %s\n", $$1, $$2}' $(MAKEFILE_LIST)
