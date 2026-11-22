# Argus Agent — Makefile
# All paths are relative to the repo root.

BACKEND_DIR  := backend
FRONTEND_DIR := frontend
CLUSTER_DIR  := cluster
PYTHON       := python3.11

.PHONY: dev test lint cluster-up cluster-down monitoring-up \
        backend-dev frontend-dev backend-install frontend-install

# ── Dev ──────────────────────────────────────────────────────────────────────

dev: backend-install frontend-install
	@echo "Starting backend and frontend dev servers..."
	@trap 'kill 0' SIGINT; \
	  ( cd $(BACKEND_DIR) && uv run uvicorn app.main:app --reload --port 8000 ) & \
	  ( cd $(FRONTEND_DIR) && npm run dev ) & \
	  wait

backend-dev:
	cd $(BACKEND_DIR) && uv run uvicorn app.main:app --reload --port 8000

frontend-dev:
	cd $(FRONTEND_DIR) && npm run dev

# ── Install ───────────────────────────────────────────────────────────────────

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

# ── Cluster ───────────────────────────────────────────────────────────────────

cluster-up:
	kind create cluster --config $(CLUSTER_DIR)/kind-config.yaml

cluster-down:
	kind delete cluster --name argus-local

# ── Monitoring ────────────────────────────────────────────────────────────────

monitoring-up:
	helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
	helm repo update
	kubectl create namespace monitoring --dry-run=client -o yaml | kubectl apply -f -
	helm upgrade --install kube-prometheus-stack prometheus-community/kube-prometheus-stack \
	  --namespace monitoring \
	  --values $(CLUSTER_DIR)/monitoring/prometheus-values.yaml \
	  --wait
