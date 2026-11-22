# Argus Agent — Makefile
# All paths are relative to the repo root.
# Recipes avoid shell-specific syntax so they run under a POSIX shell (Linux,
# macOS, Git Bash, WSL) and under cmd.exe (GNU Make on Windows).

BACKEND_DIR  := backend
FRONTEND_DIR := frontend
CLUSTER_DIR  := cluster

.PHONY: dev test lint backend-check frontend-check frontend-lock frontend-lock-check db-reset \
        cluster-up cluster-down monitoring-up \
        victims-up victims-status victims-down \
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

# `npm ci` installs exactly what package-lock.json says and never rewrites it.
# (`npm install` on Windows or macOS drops the packages only Linux needs from
# the lockfile, which then breaks CI.  To change dependencies see frontend-lock.)
frontend-install:
	cd $(FRONTEND_DIR) && npm ci --no-audit --no-fund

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

# ── Frontend lockfile (needs Docker) ──────────────────────────────────────────
#
# A lockfile written by npm on Windows or macOS can miss packages that only
# Linux needs; `npm ci` then works locally and fails in CI.  So the lockfile is
# always written on Linux:
#
#   1. edit frontend/package.json (or run `npm install <pkg>` in frontend/)
#   2. make frontend-lock          regenerate package-lock.json on Linux
#   3. make frontend-check         install from it and run the gate
#
# frontend-lock-check only verifies that the current lockfile installs on Linux.

frontend-lock:
	docker run --rm -v "$(CURDIR)/$(FRONTEND_DIR):/src" node:24 sh -c "mkdir /work && cp /src/package.json /src/package-lock.json /work/ && cd /work && npm install --package-lock-only --no-audit --no-fund && cp package-lock.json /src/package-lock.json"

frontend-lock-check:
	docker run --rm -v "$(CURDIR)/$(FRONTEND_DIR):/src:ro" node:24 sh -c "mkdir /app && cp /src/package.json /src/package-lock.json /app/ && cd /app && npm ci --ignore-scripts --no-audit --no-fund"

# ── Database ──────────────────────────────────────────────────────────────────

# Delete the local SQLite database (incidents, events, checkpoints).  Argus
# refuses to start on a file created by an older schema version; run this,
# with the server stopped, and a new file is created on the next start.
db-reset:
	cd $(BACKEND_DIR) && uv run python -m app.db.reset

# ── Cluster ───────────────────────────────────────────────────────────────────
#
# Every kubectl and helm command below names the kind cluster's context.  They
# can never touch another cluster, whatever your current kubeconfig context is.

CLUSTER_NAME := argus
KUBE_CONTEXT := kind-$(CLUSTER_NAME)
KUBECTL      := kubectl --context $(KUBE_CONTEXT)
HELM         := helm --kube-context $(KUBE_CONTEXT)

# Pinned so every machine installs the same monitoring stack.
KPS_CHART_VERSION := 93.7.0

cluster-up:
	kind create cluster --config $(CLUSTER_DIR)/kind-config.yaml --wait 120s

cluster-down:
	kind delete cluster --name $(CLUSTER_NAME)

# ── Monitoring ────────────────────────────────────────────────────────────────

# Prometheus, Alertmanager and kube-state-metrics in the "monitoring" namespace.
# The first run downloads the images and can take several minutes.
monitoring-up:
	helm repo add prometheus-community https://prometheus-community.github.io/helm-charts --force-update
	helm repo update prometheus-community
	$(HELM) upgrade --install kube-prometheus-stack prometheus-community/kube-prometheus-stack --version $(KPS_CHART_VERSION) --namespace monitoring --create-namespace --values $(CLUSTER_DIR)/monitoring/prometheus-values.yaml --wait --timeout 10m

# ── Victims (demo apps that break on purpose, namespace "crypt") ──────────────

# 1. Apply the namespace and the four apps (cursed-release as healthy revision 1).
# 2. Wait until the two apps that can run are running.
# 3. Apply the bad release of cursed-release (revision 2, an image that does not
#    exist), so the Deployment has a healthy revision to roll back to.
# Afterwards healthy-ghost runs and the other three are broken on purpose.
victims-up:
	$(KUBECTL) apply -f $(CLUSTER_DIR)/victims/
	$(KUBECTL) --namespace crypt rollout status deployment/healthy-ghost --timeout=180s
	$(KUBECTL) --namespace crypt rollout status deployment/cursed-release --timeout=180s
	$(KUBECTL) apply -f $(CLUSTER_DIR)/victims/broken/
	@echo Victims are up. healthy-ghost runs; the other three are broken on purpose.

victims-status:
	$(KUBECTL) --namespace crypt get deployments,pods

# A developer command.  The agent itself never deletes Kubernetes resources.
victims-down:
	$(KUBECTL) delete namespace crypt --ignore-not-found
