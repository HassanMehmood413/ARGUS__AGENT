# Argus Agent — Makefile
# All paths are relative to the repo root.
# Recipes avoid shell-specific syntax so they run under a POSIX shell (Linux,
# macOS, Git Bash, WSL) and under cmd.exe (GNU Make on Windows).

BACKEND_DIR  := backend
FRONTEND_DIR := frontend
CLUSTER_DIR  := cluster

.PHONY: dev test lint backend-check frontend-check db-reset \
        cluster-up cluster-down monitoring-up \
        victims-up victims-down \
        backend-dev frontend-dev backend-install frontend-install

# ── Dev ──────────────────────────────────────────────────────────────────────

# Runs both dev servers in parallel; Ctrl+C stops both.
dev: backend-install frontend-install
	@echo Starting backend and frontend dev servers...
	@$(MAKE) --no-print-directory -j2 backend-dev frontend-dev

backend-dev:
	cd $(BACKEND_DIR) && uv run uvicorn app.main:app --reload --port 8000

frontend-dev:
	cd $(FRONTEND_DIR) && npm run dev

# ── Install ───────────────────────────────────────────────────────────────────

# `uv sync` installs the runtime dependencies plus the `dev` dependency group
# (pytest, hypothesis, ruff, mypy) on the Python version in backend/.python-version.
backend-install:
	cd $(BACKEND_DIR) && uv sync

frontend-install:
	cd $(FRONTEND_DIR) && npm install

# ── Test ──────────────────────────────────────────────────────────────────────

test: backend-install
	cd $(BACKEND_DIR) && uv run pytest tests/ -v

# ── Lint ──────────────────────────────────────────────────────────────────────

lint: backend-install
	cd $(BACKEND_DIR) && uv run ruff check app/ tests/
	cd $(BACKEND_DIR) && uv run mypy app/
	cd $(FRONTEND_DIR) && npm run typecheck

# ── Backend quality gate ──────────────────────────────────────────────────────

# Lint, type-check and test the backend in one go.  This is the definition of
# done for a backend task, and what the Kiro "quality gate" hook runs.
backend-check: backend-install
	cd $(BACKEND_DIR) && uv run ruff check app/ tests/
	cd $(BACKEND_DIR) && uv run mypy app/
	cd $(BACKEND_DIR) && uv run pytest tests/ -q

# ── Frontend quality gate ─────────────────────────────────────────────────────

# Type-check, test and build the frontend.  The definition of done for a
# frontend task.
frontend-check: frontend-install
	cd $(FRONTEND_DIR) && npm run typecheck
	cd $(FRONTEND_DIR) && npm test
	cd $(FRONTEND_DIR) && npm run build

# ── Database ──────────────────────────────────────────────────────────────────

# Delete the local SQLite database (incidents, events, checkpoints).  Argus
# refuses to start on a file created by an older schema version; run this,
# with the server stopped, and a new file is created on the next start.
db-reset:
	cd $(BACKEND_DIR) && uv run python -m app.db.reset

# ── Cluster ───────────────────────────────────────────────────────────────────

cluster-up:
	kind create cluster --config $(CLUSTER_DIR)/kind-config.yaml

cluster-down:
	kind delete cluster --name argus

# ── Victims (demo apps that break on purpose, namespace "crypt") ──────────────

victims-up:
	kubectl apply -f $(CLUSTER_DIR)/victims/

# A developer command.  The agent itself never deletes Kubernetes resources.
victims-down:
	kubectl delete namespace crypt --ignore-not-found

# ── Monitoring ────────────────────────────────────────────────────────────────

monitoring-up:
	helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
	helm repo update
	kubectl create namespace monitoring --dry-run=client -o yaml | kubectl apply -f -
	helm upgrade --install kube-prometheus-stack prometheus-community/kube-prometheus-stack \
	  --namespace monitoring \
	  --values $(CLUSTER_DIR)/monitoring/prometheus-values.yaml \
	  --wait
