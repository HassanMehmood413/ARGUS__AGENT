# Argus Agent — Makefile
# All paths are relative to the repo root.
# Recipes avoid shell-specific syntax so they run under a POSIX shell (Linux,
# macOS, Git Bash, WSL) and under cmd.exe (GNU Make on Windows).

BACKEND_DIR  := backend
FRONTEND_DIR := frontend
CLUSTER_DIR  := cluster

# The local kind cluster.  Every kubectl and helm command in this file names
# its context, so none of them can touch another cluster, whatever your
# current kubeconfig context is.
CLUSTER_NAME := argus
KUBE_CONTEXT := kind-$(CLUSTER_NAME)
KUBECTL      := kubectl --context $(KUBE_CONTEXT)
HELM         := helm --kube-context $(KUBE_CONTEXT)

.PHONY: dev dev-cluster test lint backend-check frontend-check frontend-lock \
        frontend-lock-check secret-scan db-reset \
        cluster-up cluster-down monitoring-up prometheus-forward \
        victims-up victims-status victims-down rbac-check chaos-rbac telegram-check \
        backend-dev backend-dev-cluster frontend-dev backend-install frontend-install \
        image image-up cluster-install

# ── Dev ──────────────────────────────────────────────────────────────────────

# Runs both dev servers in parallel; Ctrl+C stops both.
dev: backend-install frontend-install
	@echo Starting backend and frontend dev servers...
	@$(MAKE) --no-print-directory -j2 backend-dev frontend-dev

# logging.json shows Argus's own log lines (INFO and up), as the image does.
backend-dev:
	cd $(BACKEND_DIR) && uv run uvicorn app.main:app --reload --port 8000 --log-config logging.json

frontend-dev:
	cd $(FRONTEND_DIR) && npm run dev

# ── Dev against the local cluster ─────────────────────────────────────────────

# Like `make dev`, but the backend reads the kind cluster instead of the
# built-in demo data, and a port-forward makes the cluster's Prometheus
# available on localhost:9090.  Run cluster-up, monitoring-up and victims-up
# first.  Alertmanager then calls the backend on its own, and an incident
# appears for each broken app within a few minutes.
# DRY_RUN stays true: Argus reads the cluster and changes nothing.
dev-cluster: backend-install frontend-install
	@echo Starting backend against cluster $(KUBE_CONTEXT), frontend and Prometheus port-forward...
	@$(MAKE) --no-print-directory -j3 backend-dev-cluster frontend-dev prometheus-forward

# The settings are passed as environment variables, which take precedence
# over backend/.env.
backend-dev-cluster: export KUBERNETES_MODE := real
backend-dev-cluster: export KUBERNETES_CONTEXT := $(KUBE_CONTEXT)
backend-dev-cluster: export WATCHED_NAMESPACES := crypt
backend-dev-cluster: export PROMETHEUS_URL := http://localhost:9090
backend-dev-cluster:
	cd $(BACKEND_DIR) && uv run uvicorn app.main:app --reload --port 8000 --log-config logging.json

prometheus-forward:
	$(KUBECTL) --namespace monitoring port-forward service/kube-prometheus-stack-prometheus 9090:9090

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

# ── Secret scan (needs Docker) ────────────────────────────────────────────────

# Scans every commit of the repository for secrets, as CI does.  The rules and
# the one exempt file (the tests of the redaction module) are in .gitleaks.toml.
# Run it before pushing when a commit touched keys, tokens or .env handling.
# Run it in the main checkout: inside a git worktree the container cannot see
# the history.
GITLEAKS_IMAGE := zricethezav/gitleaks:v8.30.1

secret-scan:
	docker run --rm -v "$(CURDIR):/repo" $(GITLEAKS_IMAGE) git /repo --no-banner --redact --verbose

# ── Container image (needs Docker) ────────────────────────────────────────────

# One image: the backend serves the API and the built dashboard on port 8000,
# as a non-root user, with its database on the volume /data (Dockerfile).
IMAGE := argus-agent:local

image:
	docker build -t $(IMAGE) .

# Builds the image and runs it here (docker-compose.yml): http://localhost:8000.
# It reads backend/.env when there is one; without it, the built-in demo data.
image-up:
	docker compose up --build

# ── Database ──────────────────────────────────────────────────────────────────

# Delete the local SQLite database (incidents, events, checkpoints).  Argus
# refuses to start on a file created by an older schema version; run this,
# with the server stopped, and a new file is created on the next start.
db-reset:
	cd $(BACKEND_DIR) && uv run python -m app.db.reset

# ── Cluster ───────────────────────────────────────────────────────────────────
#
# Every kubectl and helm command below names the kind cluster's context (see
# the variables at the top of this file).

# Pinned so every machine installs the same monitoring stack.
KPS_CHART_VERSION := 93.7.0

cluster-up:
	kind create cluster --config $(CLUSTER_DIR)/kind-config.yaml --wait 120s

cluster-down:
	kind delete cluster --name $(CLUSTER_NAME)

# ── Monitoring ────────────────────────────────────────────────────────────────

# Prometheus, Alertmanager and kube-state-metrics in the "monitoring" namespace,
# then the Argus alert rules for namespace "crypt".  Alertmanager is configured
# to send those alerts to the Argus webhook on your machine.
# The first run downloads the images and can take several minutes.  Running it
# again applies changed values and rules.
monitoring-up:
	helm repo add prometheus-community https://prometheus-community.github.io/helm-charts --force-update
	helm repo update prometheus-community
	$(HELM) upgrade --install kube-prometheus-stack prometheus-community/kube-prometheus-stack --version $(KPS_CHART_VERSION) --namespace monitoring --create-namespace --values $(CLUSTER_DIR)/monitoring/prometheus-values.yaml --values $(CLUSTER_DIR)/monitoring/alertmanager-values.yaml --wait --timeout 10m
	$(KUBECTL) apply -f $(CLUSTER_DIR)/monitoring/argus-alert-rules.yaml

# ── Victims (demo apps that break on purpose, namespace "crypt") ──────────────

# 1. Apply the namespace and the five apps (cursed-release as healthy revision 1).
# 2. Wait until the two apps that can run are running.
# 3. Apply the bad release of cursed-release (revision 2, an image that does not
#    exist), so the Deployment has a healthy revision to roll back to.
# Afterwards healthy-ghost runs, three apps are broken on purpose, and
# frozen-specter stops answering 4 minutes after it started.
victims-up:
	$(KUBECTL) apply -f $(CLUSTER_DIR)/victims/
	$(KUBECTL) --namespace crypt rollout status deployment/healthy-ghost --timeout=180s
	$(KUBECTL) --namespace crypt rollout status deployment/cursed-release --timeout=180s
	$(KUBECTL) apply -f $(CLUSTER_DIR)/victims/broken/
	@echo Victims are up. healthy-ghost runs, three apps are broken on purpose, and frozen-specter stops answering after 4 minutes.

victims-status:
	$(KUBECTL) --namespace crypt get deployments,pods

# A developer command.  The agent itself never deletes Kubernetes resources.
victims-down:
	$(KUBECTL) delete namespace crypt --ignore-not-found

# ── Permissions ───────────────────────────────────────────────────────────────

# Applies Argus's permissions (deploy/argus-rbac.yaml) and binds them in
# namespace crypt only (cluster/rbac/), then asks the cluster, as Argus's
# service account, about everything Argus needs and everything it must not do
# (delete, Secrets, other namespaces, the cluster).  Changes nothing else.
rbac-check:
	$(KUBECTL) apply -f $(CLUSTER_DIR)/victims/00-namespace.yaml
	$(KUBECTL) apply -f deploy/argus-rbac.yaml
	$(KUBECTL) apply -k $(CLUSTER_DIR)/rbac
	cd $(BACKEND_DIR) && uv run python scripts/rbac_check.py --context $(KUBE_CONTEXT)

# The demo's chaos buttons (DEMO_MODE=true): the argus-chaos account, which
# may only read and patch the three demo apps, and Argus's right to act as it
# (deploy/argus-chaos-rbac.yaml).  Not needed for anything but the demo.
chaos-rbac:
	$(KUBECTL) apply -f $(CLUSTER_DIR)/victims/00-namespace.yaml
	$(KUBECTL) apply -f deploy/argus-rbac.yaml
	$(KUBECTL) apply -f deploy/argus-chaos-rbac.yaml

# ── Argus inside the local cluster ─────────────────────────────────────────────

# Installs Argus in the kind cluster the way a user installs it (deploy/, through
# cluster/argus/): the image built here and loaded into kind, its Secrets
# (scripts/cluster_secrets.py: a random access code and webhook token, never
# printed), Alertmanager calling it inside the cluster, live fixes in namespace
# crypt, and the demo's chaos buttons. Run cluster-up, monitoring-up and
# victims-up first, and stop any Argus running on this machine: two of them
# would both answer the same alerts. Then open the dashboard with
#   kubectl --context kind-argus -n argus port-forward svc/argus 8000
cluster-install:
	docker build -t argus-agent:local .
	kind load docker-image argus-agent:local --name $(CLUSTER_NAME)
	cd $(BACKEND_DIR) && uv run python scripts/cluster_secrets.py --context $(KUBE_CONTEXT)
	$(HELM) upgrade --install kube-prometheus-stack prometheus-community/kube-prometheus-stack --version $(KPS_CHART_VERSION) --namespace monitoring --values $(CLUSTER_DIR)/monitoring/prometheus-values.yaml --values $(CLUSTER_DIR)/monitoring/alertmanager-values.yaml --values $(CLUSTER_DIR)/monitoring/alertmanager-in-cluster-values.yaml --wait --timeout 10m
	$(KUBECTL) apply -k $(CLUSTER_DIR)/argus
	$(KUBECTL) apply -f deploy/argus-chaos-rbac.yaml
	$(KUBECTL) --namespace argus rollout restart deployment/argus
	$(KUBECTL) --namespace argus rollout status deployment/argus --timeout=180s

# ── Telegram ──────────────────────────────────────────────────────────────────

# Says which bot TELEGRAM_BOT_TOKEN belongs to; without TELEGRAM_CHAT_ID, lists
# the chats that write to it (to find the id); with it, sends a test message.
# Run it while Argus is stopped: Telegram gives a bot's updates to one reader.
telegram-check:
	cd $(BACKEND_DIR) && uv run python scripts/telegram_check.py
