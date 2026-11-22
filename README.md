# Argus Agent 👁

An AI on-call agent for Kubernetes. When an app breaks — crash loops, OOM kills,
bad deployments, CPU overload — Argus collects evidence, finds the root cause with
an LLM, proposes a fix, asks a human to approve risky changes, applies the fix, and
writes an incident report.

The UI is a **haunted graveyard dashboard**: each app is a grave, broken pods appear
as undead, severity shows as fog, and approving a risky fix is "sealing the ritual".

---

## Prerequisites

| Tool | Version |
|------|---------|
| Python | 3.11 (uv downloads it automatically if it is missing) |
| [uv](https://github.com/astral-sh/uv) | latest |
| Node.js | 22.13+ or 24+ |
| make | any |

Only for the local cluster (not needed for the quickstart):

| Tool | Version |
|------|---------|
| Docker | running (Docker Desktop on Windows and macOS) |
| [kind](https://kind.sigs.k8s.io/) | 0.30+ |
| kubectl | latest |
| Helm | 3 or 4 |

---

## Quickstart

```bash
# 1. Clone and enter the repo
git clone https://github.com/devtayyabsajjad/Argus-Agent.git
cd Argus-Agent

# 2. Start backend + frontend in watch mode
make dev
```

Then open the dashboard at **http://localhost:5173** and click
**Summon test incident**.

`make dev` starts:
- FastAPI backend on **http://localhost:8000** (hot-reload via uvicorn)
- Vite frontend on **http://localhost:5173** (HMR)

Both use `DRY_RUN=true` and `LLM_PROVIDER=fake` by default — no API key or cluster
needed to see the dashboard in action.

---

## Local cluster with the demo victims

A real Kubernetes cluster on your machine, with monitoring and four small apps, three
of which are broken on purpose.

```bash
make cluster-up       # kind cluster "argus" (kubectl context: kind-argus)
make monitoring-up    # Prometheus, Alertmanager, kube-state-metrics (first run: a few minutes)
make victims-up       # the four demo apps in namespace "crypt"
make victims-status   # see what is broken
```

| App | What is wrong | The fix |
|-----|---------------|---------|
| `healthy-ghost` | nothing; it is the control | none |
| `memory-zombie` | needs ~100 MiB, limited to 64 MiB: OOMKilled | raise the memory limit |
| `crash-wraith` | exits with code 1 on every start | none; it needs a human |
| `cursed-release` | its second release uses an image that does not exist | roll back |

Every make target names the `kind-argus` context, so these commands can never change
another cluster in your kubeconfig. `make victims-down` and `make cluster-down` remove
everything again.

To send a hand-made alert to a running backend (it must watch the namespace:
`WATCHED_NAMESPACES=crypt`):

```bash
python scripts/seed_incident.py --deployment memory-zombie
```

Until Phase 2, Argus diagnoses these apps from built-in fake data that mirrors them;
it does not read the cluster yet.

---

## All make targets

| Target | What it does |
|--------|-------------|
| `make dev` | Start backend + frontend dev servers |
| `make test` | Run pytest suite |
| `make lint` | Ruff + mypy (backend), tsc (frontend) |
| `make backend-check` | Backend quality gate: ruff, mypy and the full test suite |
| `make frontend-check` | Frontend quality gate: typecheck, tests and build |
| `make frontend-lock` | Regenerate the frontend lockfile on Linux (in Docker) after a dependency change |
| `make frontend-lock-check` | Check on Linux (in Docker) that the frontend lockfile installs, as CI does |
| `make db-reset` | Delete the local database (needed after a schema change; stop the server first) |
| `make cluster-up` | Create local kind cluster (`argus`) |
| `make cluster-down` | Destroy the kind cluster |
| `make monitoring-up` | Install kube-prometheus-stack via Helm |
| `make victims-up` | Deploy the demo apps that break on purpose (namespace `crypt`) |
| `make victims-status` | Show the demo apps and their pods |
| `make victims-down` | Remove the demo apps |

---

## Environment variables

| Variable | Default | Description |
|----------|---------|-------------|
| `DRY_RUN` | `true` | When true, no Kubernetes writes are executed |
| `WATCHED_NAMESPACES` | `default` | Comma-separated list of namespaces Argus may read and act on |
| `LLM_PROVIDER` | `fake` | `fake` or `openai` |
| `OPENAI_API_KEY` | — | Required only when `LLM_PROVIDER=openai` |
| `OPENAI_MODEL` | `gpt-4o-mini` | OpenAI model name |
| `KUBERNETES_MODE` | `fake` | Where cluster data comes from: `fake` (built-in demo apps, no cluster needed) or `real` (read the cluster and Prometheus) |
| `KUBERNETES_CONTEXT` | — | kubeconfig context to use when `KUBERNETES_MODE=real`; empty means the current context. Set it (local cluster: `kind-argus`) so Argus can only reach the cluster you mean |
| `KUBERNETES_TIMEOUT_SECONDS` | `10` | Longest a single Kubernetes API call may take, in seconds (1–120) |
| `PROMETHEUS_URL` | `http://localhost:9090` | Base URL of the Prometheus instance (`http://` or `https://`) |
| `PROMETHEUS_TIMEOUT_SECONDS` | `10` | Longest a single Prometheus query may take, in seconds (1–120) |
| `WEBHOOK_TOKEN` | — | Shared secret for the Alertmanager webhook. When set, a request must carry it as a bearer token or it gets `401`. Empty means anyone who can reach the port can create incidents: acceptable only on your own machine |
| `DATABASE_URL` | `sqlite:///argus.db` | SQLite database path |
| `MAX_CONCURRENT_RUNS` | `4` | How many incidents are investigated at once; more wait as `pending` |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated browser origins allowed to call the API (`*` is not accepted) |
| `CONFIDENCE_THRESHOLD` | `0.8` | Minimum LLM confidence (0.0–1.0) to skip human approval |
| `AUTO_APPROVE_RISK_LEVELS` | `low` | Risk levels eligible for auto-approval. Only `low` or empty (approve everything by hand) is accepted; the backend refuses to start if `medium` or `high` is listed |

Copy `backend/.env.example` to `backend/.env` and edit it before running with a real
cluster. The backend reads `.env` from the `backend/` directory.

---

## Project layout

```
(repository root)/
├── backend/        Python 3.11 · FastAPI · LangGraph
├── frontend/       React · TypeScript · Vite · Tailwind CSS
├── cluster/        kind config · Helm values · demo victim apps
├── scripts/        developer utilities
└── .kiro/          specs, steering, hooks (tracked in VCS)
```

---

## Safety

- `DRY_RUN=true` by default. No Kubernetes writes happen unless you explicitly set
  `DRY_RUN=false`. Real writes are not implemented yet: with `DRY_RUN=false` a fix
  fails with a clear error instead of pretending to succeed.
- Only four actions are allowlisted: `restart_deployment`, `rollback_deployment`,
  `scale_deployment`, `set_memory_limit`. Nothing else can be executed.
- Argus never touches namespaces outside `WATCHED_NAMESPACES`. Alerts for any other
  namespace are skipped.
- Any action with `medium` or `high` risk requires explicit human approval before it
  runs. This cannot be configured away: settings fail to load if
  `AUTO_APPROVE_RISK_LEVELS` contains `medium` or `high`.
- Kubernetes resources are never deleted.
