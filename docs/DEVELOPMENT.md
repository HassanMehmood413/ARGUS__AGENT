# Develop and test Argus

[Back to the project](../README.md) · [How we used Kiro](KIRO.md)

This guide covers running Argus from source, publishing the public installer,
and testing it on a local cluster.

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

Then open **http://localhost:5173/setup** (the Summoning Circle) and, under **Test
Argus**, click **Summon test incident**; the graveyard at `/dashboard` shows Argus at
work.

`make dev` starts:
- FastAPI backend on **http://localhost:8000** (hot-reload via uvicorn)
- Vite frontend on **http://localhost:5173** (HMR): the landing page at `/`, the
  dashboard at `/dashboard`

Both use `DRY_RUN=true`, `LLM_PROVIDER=fake` and `KUBERNETES_MODE=fake` by default: no
API key or cluster needed to see the dashboard in action.

## Host the public installer on Vercel

Import the Argus GitHub repository as a Vercel project with these settings.

| Setting | Value |
| --- | --- |
| Production branch | `main` |
| Root Directory | `frontend` |
| Framework Preset | Vite |
| Node.js Version | `24.x` |
| Install Command | `npm ci` |
| Build Command | `VITE_ARGUS_PUBLIC_SITE=1 npm run build` |
| Output Directory | `dist` |

Keep the Build Command override off so
[`frontend/vercel.json`](../frontend/vercel.json) sets the public-site flag for
both Preview and Production builds. The site uses the generated `vercel.app`
address and generates the installation file in the browser. Set provider and
notification credentials in each user's install file when they choose to use them.

Open the preview on a phone and a desktop. Open `/connect` directly, download the
installer, and confirm that the site makes zero requests to the Argus API.
Check the production address signed out and run
[the judge test build](../examples/memos/README.md#judge-test-build) to verify the
install path.

---

## Local cluster with the demo victims

For a recording with one independent application, follow the
[Memos integration walkthrough](../examples/memos/README.md). It starts an unmodified
notes app, installs Argus through the customer generator, and demonstrates a real
failed release, approved rollback and persistence of a saved note in a separate
cluster. The five-victim environment below is a different demo.

A real Kubernetes cluster on your machine, with monitoring and five small apps, four
of which break on purpose.

```bash
make cluster-up       # kind cluster "argus" (kubectl context: kind-argus)
make monitoring-up    # Prometheus, Alertmanager, kube-state-metrics (first run: a few minutes)
make victims-up       # the five demo apps in namespace "crypt"
make victims-status   # see what is broken
```

| App | What is wrong | The fix |
|-----|---------------|---------|
| `healthy-ghost` | nothing; it is the control | none |
| `memory-zombie` | needs ~100 MiB, limited to 64 MiB: OOMKilled | raise the memory limit to 128 MiB |
| `crash-wraith` | exits with code 1 on every start | none; it needs a human |
| `cursed-release` | its second release uses an image that does not exist | roll back |
| `frozen-specter` | stops answering 4 minutes after each start; the process stays alive, so Kubernetes does not restart it | restart |

Every make target names the `kind-argus` context, so these commands can never change
another cluster in your kubeconfig. `make victims-down` and `make cluster-down` remove
everything again.

### Watch Argus investigate the real cluster

```bash
make dev-cluster      # backend reading the cluster, frontend, Prometheus port-forward
```

`make dev-cluster` is `make dev` with `KUBERNETES_MODE=real`: the backend reads pods,
logs, events and revisions from the `kind-argus` cluster and metrics from its
Prometheus. Nothing else is needed. `make monitoring-up` has already told Alertmanager
to send the alerts of namespace `crypt` to the backend on your machine, so within a few
minutes the dashboard at **http://localhost:5173/dashboard** shows one incident per
broken app:

| App | Alert | What Argus finds | What it does |
|-----|-------|------------------|--------------|
| `memory-zombie` | `ArgusContainerOOMKilled` | last termination `OOMKilled` (exit code 137), limit 64Mi | proposes `set_memory_limit` from 64Mi to 128Mi (one fix at most doubles it) and waits for your approval |
| `cursed-release` | `ArgusContainerImagePullFailed` | status `ImagePullBackOff`; revision 1 was healthy | proposes `rollback_deployment` and waits for your approval |
| `crash-wraith` | `ArgusContainerCrashLooping` | status `CrashLoopBackOff`, exit code 1, reason `Error` | does nothing and hands it to a human (`escalated`): the app exits by itself, and Kubernetes is already restarting it |
| `frozen-specter` | `ArgusContainerNotResponding` | running, never restarted, readiness probe failing | restarts it (low risk, automatic) |

`frozen-specter` needs about 7 minutes: it runs for 4 minutes, and the alert waits for 2
more before it fires.

After `make cluster-install`, Alertmanager calls Argus inside the cluster instead of
the backend on your machine; `make monitoring-up` points it back at your machine.

With `DRY_RUN=true` (the default) Argus reads the cluster and changes nothing: approving
a fix records what it would do. With `DRY_RUN=false` the fix is written to the
Deployment (see [Let Argus fix them](#let-argus-fix-them)).

The alert rules are in `cluster/monitoring/argus-alert-rules.yaml`, the Alertmanager
routing in `cluster/monitoring/alertmanager-values.yaml`. Alertmanager reaches the
backend as `host.docker.internal:8000`, which works with Docker Desktop on Windows and
macOS. On Linux, use the address described at the top of the routing file.

To send a hand-made alert to a running backend (it must watch the namespace:
`WATCHED_NAMESPACES=crypt`):

```bash
python scripts/seed_incident.py --deployment memory-zombie
```

Without a cluster, `make dev` runs the same flow on built-in data that mirrors these
five apps (`KUBERNETES_MODE=fake`, the default).

### Let Argus fix them

To let Argus change the cluster, put this into `backend/.env` and start
`make dev-cluster` again:

```bash
DRY_RUN=false
ACCESS_CODE=<a code of at least 12 characters>
```

The dashboard asks for the access code once per browser session; approving a fix also
needs your name, which is recorded with the decision. In Telegram (see
[Telegram](INSTALLATION.md#telegram)) the buttons are enough: Telegram says who pressed.

| App | What happens |
|-----|--------------|
| `memory-zombie` | You approve. The memory limit goes from 64Mi to 128Mi, Argus watches the new pod until it has been healthy for 20 seconds, and the incident is resolved. The case file shows the Deployment before and after |
| `cursed-release` | You approve. The pod template of the last healthy revision is put back, and the rollout is verified |
| `crash-wraith` | Nothing is changed; a human has to fix the app |
| `frozen-specter` | Restarted by itself (low risk), verified, resolved. A few minutes later it freezes again, and this time the restart waits for you: within `FIX_COOLDOWN_MINUTES` of a fix a human decides |

If the app has not recovered `VERIFY_TIMEOUT_SECONDS` after a fix, the incident goes to a
human with what Argus saw last. See [Safety](CONFIGURATION.md#safety) for what a live fix can and cannot
do. `make victims-up` breaks the apps again.

---

## All make targets

| Target | What it does |
|--------|-------------|
| `make dev` | Start backend + frontend dev servers (built-in demo data, no cluster) |
| `make dev-cluster` | The same, with the backend reading the local kind cluster, plus a Prometheus port-forward |
| `make prometheus-forward` | Make the cluster's Prometheus available on `localhost:9090` |
| `make test` | Run pytest suite |
| `make lint` | Ruff + mypy (backend), tsc (frontend) |
| `make backend-check` | Backend quality gate: ruff, mypy and the full test suite |
| `make frontend-check` | Frontend quality gate: typecheck, tests and build |
| `make frontend-lock` | Regenerate the frontend lockfile on Linux (in Docker) after a dependency change |
| `make frontend-lock-check` | Check on Linux (in Docker) that the frontend lockfile installs, as CI does |
| `make secret-scan` | Scan every commit for secrets with gitleaks (in Docker), as CI does |
| `make db-reset` | Delete the local database (needed after a schema change; stop the server first) |
| `make image` | Build the container image `argus-agent:local` (see [Docker quickstart](../README.md#quickstart)) |
| `make image-up` | Build the image and run it with `docker compose`: the dashboard and the API on `http://localhost:8000` |
| `make cluster-install` | Install Argus inside the local kind cluster as a user would (`deploy/` through `cluster/argus/`): the image built here, its Secrets (random, never printed), Alertmanager calling it in the cluster, live fixes in `crypt` and the chaos buttons (see [Install it in a cluster](INSTALLATION.md#install-it-in-a-cluster)) |
| `make cluster-up` | Create local kind cluster (`argus`) |
| `make cluster-down` | Destroy the kind cluster |
| `make monitoring-up` | Install kube-prometheus-stack via Helm, the Argus alert rules and the Alertmanager routing (safe to run again) |
| `make victims-up` | Deploy the demo apps that break on purpose (namespace `crypt`) |
| `make victims-status` | Show the demo apps and their pods |
| `make victims-down` | Remove the demo apps |
| `make rbac-check` | Apply Argus's permissions (`deploy/argus-rbac.yaml`), bind them in namespace `crypt`, and check them as Argus's service account |
| `make chaos-rbac` | For the demo's chaos buttons (`DEMO_MODE=true`): the `argus-chaos` account, which may only read and patch the three demo apps, and Argus's right to act as it (`deploy/argus-chaos-rbac.yaml`) |
| `make telegram-check` | Say which bot `TELEGRAM_BOT_TOKEN` belongs to, list the chats that write to it, or send a test message to `TELEGRAM_CHAT_ID` (see [Telegram](INSTALLATION.md#telegram)) |

---

## Tests

The test suite needs no key and opens no connection: a guard in
`backend/tests/conftest.py` fails any test that tries to reach another machine. The
tests replay answers recorded from the real model (`backend/tests/fixtures/llm/`). To
record them again, for example after a change of the prompt, run by hand:

```bash
cd backend
uv run python scripts/record_llm_fixtures.py --env-file .env
```

It reads `OPENAI_API_KEY`, `OPENAI_BASE_URL` and `OPENAI_MODEL` from that file (or from
the environment), sends one request per broken demo app, and prints only the names of
the files it writes. The stored answers keep no response id and nothing that looks
like a key.

---

## Project layout

```
(repository root)/
├── backend/        Python 3.11 · FastAPI · LangGraph
├── frontend/       React · TypeScript · Vite · Tailwind CSS · Magic UI · three.js
├── cluster/        kind config · Helm values · demo victim apps
├── scripts/        developer utilities
└── .kiro/          specs, steering, hooks (tracked in VCS)
```
