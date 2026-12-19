BUNDLED_PYTHON := $(HOME)/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3
PYTHON ?= $(if $(wildcard $(BUNDLED_PYTHON)),$(BUNDLED_PYTHON),python3)
BUNDLED_NODE := $(HOME)/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node
NODE ?= $(if $(wildcard $(BUNDLED_NODE)),$(BUNDLED_NODE),node)
APP_PYTHON = .venv/bin/python
RUNTIME_DIR ?= $(HOME)/.codex/runtime-envs/atlasiq-platform

.PHONY: setup dev seed-demo test lint health build contracts
# Canonical exact-pin dependency install set (A31):
# requirements-platform.lock is used by every install path (local Makefile setup
# and deploy/render, deploy/mining-demo, deploy/workflows Dockerfiles).
# requirements.txt and requirements-dev.txt are direct-declaration manifests
# validated against that lock by tests/test_dependency_declaration.py; they are
# not a separate deploy install path. See docs/agent-team/a31-dependency-reconciliation.md.
setup:
	$(PYTHON) -c 'import sys; assert sys.version_info >= (3,10), "Python 3.10+ is required; choose PYTHON=/path/to/python3.12"'
	$(PYTHON) -m venv "$(RUNTIME_DIR)"
	test -e .venv || ln -s "$(RUNTIME_DIR)" .venv
	$(APP_PYTHON) -m pip install -r requirements-platform.lock
dev:
	$(APP_PYTHON) -m corridor_lifeline.mining_server --port 8780 --monitor
seed-demo:
	$(APP_PYTHON) -m corridor_lifeline.mining_admin seed --database output/mining/mining.sqlite3
test:
	$(APP_PYTHON) -m unittest discover -s tests -v
	$(NODE) --test tests/frontend-*.test.cjs
lint:
	$(APP_PYTHON) -m compileall -q corridor_lifeline
	$(NODE) --check corridor_lifeline/dashboard_assets/mining.js
	$(NODE) --check corridor_lifeline/dashboard_assets/live-agents.js
	$(NODE) --check corridor_lifeline/dashboard_assets/workspace.js
	$(NODE) --check corridor_lifeline/dashboard_assets/planning.js
	$(NODE) --check corridor_lifeline/dashboard_assets/formatters.js
	$(NODE) --check corridor_lifeline/dashboard_assets/mining-map.mjs
	$(NODE) --check corridor_lifeline/dashboard_assets/workflows.js
	$(NODE) --check corridor_lifeline/dashboard_assets/map-controls.js
health:
	curl --fail --silent http://127.0.0.1:8780/api/health
build:
	docker compose -f deploy/mining-demo/compose.yaml build

contracts:
	PYTHONPATH=. $(APP_PYTHON) scripts/export_openapi.py
