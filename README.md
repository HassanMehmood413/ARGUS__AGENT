# Argus Agent 🦉

**Production breaks at midnight. Argus takes the first call.**

A payments pod stops responding. Customers wait at checkout or time out. An engineer
must become available, investigate, choose a safe fix, restore the application and
verify recovery. Every extra minute prolongs the disruption.

Argus is an always-on teammate for your Kubernetes production team. When an app
breaks (killed for using too much memory, a release whose image cannot be pulled,
a crash loop, a process that stops
answering), Argus gathers the evidence, finds the root cause, fixes what is safe by
itself, asks before risky changes, checks the result, and tells your engineer what
happened and what it did. Approve directly in Telegram, or follow a Slack message
to your private dashboard.

[![Argus hero animation: traffic flows, a payments pod stops responding, requests wait, and Argus restores service](docs/images/hero-cluster.gif)](video/20261125-0728-42.3603611.mp4)

Recorded from the landing-page animation. [Original MP4](video/20261125-0728-42.3603611.mp4).

The hero illustrates a production incident. The
[real-app Telegram walkthrough](examples/memos/TELEGRAM-DEMO.md) installs Argus beside
an independent Memos app: one failure recovers automatically; the next waits for
your approval before rollback. The saved note survives, and a new save proves
requests can succeed after recovery.

A fix is one of four bounded actions (restart, roll back, scale up, raise a memory
limit), written as one patch to the Deployment, at most once. Argus starts in dry run:
it says what it would do and changes nothing until you let it. The diagnosis comes from
a model (OpenAI, OpenRouter, Claude, Gemini, Grok or another OpenAI-compatible API
over HTTPS), checked by rules in code, or from the rules alone.

Argus supports bounded recovery actions; failures it cannot safely fix need a
person. Its verifier checks workload health. Applications still own request
retries, idempotency and reconciliation of timed-out orders or payments.

The dashboard is a haunted graveyard: each app is a grave that says in plain words how
it is, and approving a fix is sealing the ritual.

The loop is **Detect, Investigate, Approve, Fix, Verify**. The owl watches an
investigation, a seal asks for approval, and a relit candle marks a verified fix.
Each state also has a plain label and icon.

![Argus running against the real verification cluster](docs/images/dashboard.png)

```mermaid
flowchart LR
  K[Kubernetes watcher] --> I[Evidence and diagnosis]
  A[Optional Alertmanager] --> I
  I --> G[Approval and safety guards]
  G --> F[Bounded patch, applied once]
  F --> V[Verify recovery]
  V --> D[Case file and notifications]
```

---

## Run it with Docker

One image serves the dashboard and the API on one port. Only Docker is needed:

```bash
docker compose up --build
```

Then open **http://localhost:8000**. Without `backend/.env` it runs on the built-in
demo data with `DRY_RUN=true`; with one, it uses your settings (see
[Environment variables](#environment-variables); set `PUBLIC_BASE_URL` to
`http://localhost:8000` there, so the links in messages lead to it). The database is
kept on the volume `argus-data`. The image runs as a non-root user (uid 10001) and
holds no settings and no secrets: they come from the environment when it starts.

`make image` builds the image alone (`argus-agent:local`). To watch a real cluster,
the container needs a kubeconfig whose API server it can reach (see the comments in
`docker-compose.yml`); a kind cluster's address, `127.0.0.1`, is not reachable from
inside a container.

---

## Install it in a cluster

The landing page ends with **Connect your cluster** at `/#connect`; the dashboard's
Connect link leads there too. The old `/connect` address redirects to this section.
Choose namespaces, a diagnosis provider and one notification channel (Telegram or
Slack), or dashboard only, then download `argus-install.yaml`. The page
creates the file on your device; it makes no API requests and stores no credentials
in browser storage. It includes a generated access code, webhook token and one
RoleBinding per watched namespace. Keep the file private; it is ignored by Git.

Use an image your cluster can pull, or build this repository and choose your image
under **Advanced**. The default release image is usable only after it has been
published with public pull access. Each app namespace must already exist and the
cluster needs a default storage class for the SQLite volume. Replace `<your-context>`
with the intended context from `kubectl config get-contexts`:

```bash
kubectl --context <your-context> apply -f argus-install.yaml
kubectl --context <your-context> -n argus rollout status deployment/argus
kubectl --context <your-context> -n argus port-forward svc/argus 8000:8000
```

The page walks through selecting your cluster context, applying the file, checking
the rollout, opening the dashboard and checking your apps. It supplies copyable
commands and explains common image, storage and permission failures. Choose a
different local port, such as 8001, if 8000 is occupied.

Open **http://localhost:8000/dashboard**. Each business installs its own Argus with
its own dashboard and database. Case files identify the affected namespace,
Deployment and pod; this is how you tell which app a log or fix belongs to. The
public demo does not collect customers' incidents. Start in dry run. To enable real fixes,
change `DRY_RUN` to `"false"` in the file, apply it again and run
`kubectl --context <your-context> -n argus rollout restart deployment/argus`.
Persistent problems that were only simulated are investigated afresh; their previous
approvals never carry over. Copy the downloaded access code into **Unlock** to decide
on live fixes. For links from a phone, use a dashboard address the phone can reach.

### Diagnosis providers

Choose built-in rules without a key, or use one of these direct connections. The
form fills in the endpoint and model; you can override the model if your account
needs another one that supports structured JSON output.

| Choice | API recipient | Default model | `OPENAI_BASE_URL` |
| --- | --- | --- | --- |
| OpenAI | OpenAI | `gpt-4o-mini` | empty |
| OpenRouter | OpenRouter and the selected model's provider | `openai/gpt-4o-mini` | `https://openrouter.ai/api/v1` |
| Claude | Anthropic | `claude-sonnet-4-6` | `https://api.anthropic.com/v1` |
| Gemini | Google | `gemini-3.5-flash-lite` | `https://generativelanguage.googleapis.com/v1beta/openai` |
| Grok | xAI | `grok-4.7` | `https://api.x.ai/v1` |

The setting names describe the shared API transport: all five use
`LLM_PROVIDER=openai`, the chosen provider's key as `OPENAI_API_KEY`, and its model
as `OPENAI_MODEL`. No OpenAI account is needed for Claude, Gemini or Grok. Claude's
optional `ANTHROPIC_WORKSPACE_ID` is needed only for personal/service-account keys
that are not scoped to a workspace. Keys go in the Kubernetes Secret, never in
the ConfigMap. Provider availability and model access depend on your account.

The implementation follows the providers' compatibility documentation:
[Anthropic](https://platform.claude.com/docs/en/cli-sdks-libraries/libraries/openai-sdk),
[Gemini](https://ai.google.dev/gemini-api/docs/openai) and
[xAI structured outputs](https://docs.x.ai/developers/model-capabilities/text/structured-outputs).

### Manual installation

Argus runs inside the cluster it watches, with its own service account and only the
rights it needs (`deploy/argus-rbac.yaml`: read pods, logs, events, ReplicaSets and
Deployments, and patch Deployments; no Secrets, no delete, nothing cluster-wide).

```bash
# 0. The image, where your cluster can pull it; name it under images: in
#    deploy/kustomization.yaml
docker build -t <registry>/argus-agent:0.1.0 .
docker push <registry>/argus-agent:0.1.0

# 1. The secrets, from your shell, never in a file
kubectl create namespace argus
kubectl -n argus create secret generic argus-secrets \
  --from-literal=ACCESS_CODE=<a long random string> \
  --from-literal=WEBHOOK_TOKEN=<another one>

# 2. Let Argus into each namespace it should watch, and nowhere else
kubectl -n <namespace> create rolebinding argus-agent \
  --clusterrole=argus-agent --serviceaccount=argus:argus-agent

# 3. Set WATCHED_NAMESPACES in deploy/argus.yaml, then install
kubectl apply -k deploy/

# 4. Open the dashboard
kubectl -n argus port-forward svc/argus 8000
```

It starts in dry run: it reads, diagnoses and says what it would do, and changes
nothing until you set `DRY_RUN` to `"false"` in `deploy/argus.yaml`. Its settings are
in the ConfigMap there; add `OPENAI_API_KEY` (with `LLM_PROVIDER: "openai"`),
`TELEGRAM_BOT_TOKEN` or `NOTIFY_SLACK_WEBHOOK_URL` to the Secret for diagnoses by a
model and for messages.

Argus looks at the pods of the watched namespaces by itself every 15 seconds
(`WATCH_INTERVAL_SECONDS`) and opens an incident for a container that was killed for
using too much memory, is crash-looping, cannot pull its image, or runs without being
ready, once the problem has lasted (30 seconds to 2 minutes), so it needs no Prometheus
or Alertmanager. If you run them already, the Summoning Circle (`/setup`) gives you the
alert rules for your namespaces (`kubectl apply -f argus-alert-rules.yaml`) and the
Alertmanager configuration to add (put its route first, with your webhook token), which
sends exactly those alerts to `http://argus.argus.svc.cluster.local:8000`; a problem both
report is still one incident.
SQLite is kept on a 1 GiB volume, so Argus runs as one replica.
Run one application process; multiple Uvicorn workers are not supported with this
SQLite deployment.

Pushing a version tag (`v0.1.0`) runs `.github/workflows/release.yml`: it builds the
image, checks that it starts and serves, and publishes it as
`ghcr.io/devtayyabsajjad/argus-agent:<version>`, the name `deploy/kustomization.yaml`
already uses; step 0 is then not needed. For installs without registry credentials,
configure public access for the container package and verify an anonymous pull.
Check the package's own [access and visibility settings](https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility)
before sharing the default installer.

`make cluster-install` does all of this in the local kind cluster below, with the
image built on your machine, live fixes in namespace `crypt` and the chaos buttons.

---

## What Argus tells you

When a run stops or pauses, Argus sends one message in plain words to each configured
channel (Telegram, Slack, or any endpoint that takes JSON: `TELEGRAM_BOT_TOKEN`,
`NOTIFY_SLACK_WEBHOOK_URL`, `NOTIFY_WEBHOOK_URL`): what happened, what it did, and,
before a major fix, what it wants to do and why it asks. A fix it applied by
itself (from the exit check on the kind cluster):

```text
✅ frozen-specter in crypt is healthy again

What happened: The application is not responding to readiness probes, causing it to be marked as not ready despite running.
What I did: I restarted frozen-specter (a rolling restart).
It is low risk and my confidence was 100%, so I did it without asking.
Result: healthy and stable 25 s after the fix.

Case file: http://localhost:5173/incidents/<id>
```

A major fix waits for you:

```text
🟡 memory-zombie in crypt needs your OK

What happened: The container 'app' was killed due to exceeding its memory limit of 64Mi, resulting in an OOMKilled status.
What I want to do: Raise the memory limit of container app from 64Mi to 128Mi.
Why I ask: A memory limit change is medium risk, and medium risk always waits for a human.
Approve or reject it in the case file.

Case file: http://localhost:5173/incidents/<id>
```

Once you decide, the next message says who decided and what came of it. A fix waits for
a human when any of its actions is medium or high risk, when Argus fixed the same app
less than `FIX_COOLDOWN_MINUTES` ago, when it cannot see a pod of the app, when the
model could not be reached, or when its confidence is below `CONFIDENCE_THRESHOLD`; the
message names every reason that applies. Escalations, failures and dry runs get a
message too, and every text that comes from the model or the cluster is redacted and
cut before it is sent.

### Telegram

For the **scratch setup and two-command Telegram recording**, follow
[this demo guide](examples/memos/TELEGRAM-DEMO.md): the first problem is repaired
automatically; the second waits for your Telegram Approve button before rollback.

1. In Telegram, talk to **@BotFather**, send `/newbot`, and follow its two questions.
   Put the token it gives you in `backend/.env` as `TELEGRAM_BOT_TOKEN=...` (never in a
   chat, an issue or a commit).
2. Run `make telegram-check` and send any message to your new bot while it waits: it
   prints the chat's id. Put it in `backend/.env` as `TELEGRAM_CHAT_ID=...`.
3. Run `make telegram-check` again: a test message arrives in that chat.

Each incident then gets one message in that chat, and every later message about it is a
reply to the first, so one incident reads as one conversation. A fix that waits for you
carries **Approve** and **Reject** buttons: a press is recorded exactly like a decision
on the dashboard, the buttons go, an approval is answered at once ("Applying the fix
now"), and the result follows in the same thread. Argus reads the presses itself (long
polling), so it needs no public address.

Who may press: in a private chat with the bot, its owner; in a group, only the people
in `TELEGRAM_APPROVER_IDS` (without them, a group gets the messages without buttons).
Anyone else's press changes nothing. A decision made on the dashboard is told in the
thread too. Run the check while Argus is stopped: Telegram gives a bot's updates to one
reader at a time.

---

## Environment variables

| Variable | Default | Description |
|----------|---------|-------------|
| `DRY_RUN` | `true` | When true, no Kubernetes writes are executed |
| `WATCHED_NAMESPACES` | `default` | Comma-separated list of namespaces Argus may read and act on |
| `LLM_PROVIDER` | `fake` | `fake` or `openai` |
| `OPENAI_API_KEY` | empty | Required only when `LLM_PROVIDER=openai`. The backend refuses to start without it |
| `OPENAI_MODEL` | `gpt-4o-mini` | Model name. With OpenRouter it carries the vendor: `openai/gpt-4o-mini` |
| `OPENAI_BASE_URL` | empty | Where the key is sent. Empty means OpenAI's own API; for OpenRouter `https://openrouter.ai/api/v1`. Must be `https`. The key goes there and nowhere else: the backend refuses to start if the key and the address do not belong together |
| `ANTHROPIC_WORKSPACE_ID` | empty | Optional workspace ID for unscoped Anthropic keys; sent only to Anthropic. Workspace-scoped keys leave this empty |
| `LLM_TIMEOUT_SECONDS` | `30` | Longest one LLM call may take, in seconds (1–120) |
| `LLM_MAX_OUTPUT_TOKENS` | `1200` | Most tokens one LLM answer may have (100–4000); enough for a structured diagnosis, small enough to bound the cost |
| `MAX_LLM_CALLS_PER_INCIDENT` | `2` | Most LLM calls for one incident, retries included (1–5). Only a timeout, a connection error, a rate limit or a server error is retried, and only once. When no call gives a usable answer, the built-in rules diagnose the incident, and any fix they propose waits for approval |
| `LLM_DAILY_TOKEN_BUDGET` | `0` | Most tokens (sent and received) the LLM may use per day, from midnight UTC; `0` means no limit. Once reached, the built-in rules diagnose until midnight, any fix they propose waits for approval, and the dashboard says so. A diagnosis uses a few thousand tokens |
| `KUBERNETES_MODE` | `fake` | Where cluster data comes from: `fake` (built-in demo apps, no cluster needed) or `real` (read the cluster and Prometheus) |
| `KUBERNETES_CONTEXT` | empty | kubeconfig context to use when `KUBERNETES_MODE=real`; empty means the current context. Set it (local cluster: `kind-argus`) so Argus can only reach the cluster you mean |
| `KUBERNETES_TIMEOUT_SECONDS` | `10` | Longest a single Kubernetes API call may take, in seconds (1–120) |
| `PROMETHEUS_URL` | `http://localhost:9090` | Base URL of the Prometheus instance (`http://` or `https://`) |
| `PROMETHEUS_TIMEOUT_SECONDS` | `10` | Longest a single Prometheus query may take, in seconds (1–120) |
| `WEBHOOK_TOKEN` | empty | Shared secret for the Alertmanager webhook. When set, a request must carry it as a bearer token or it gets `401`. Empty means anyone who can reach the port can create incidents: acceptable only on your own machine. Required when `DEMO_MODE=true` |
| `ACCESS_CODE` | empty | Needed to approve a fix or start an investigation by hand when `DRY_RUN=false` or `DEMO_MODE=true` (header `X-Access-Code`; the dashboard asks for it once per session). At least 12 characters; the backend refuses to start without it in those modes |
| `DEMO_MODE` | `false` | The public demo. Requires `ACCESS_CODE` and `WEBHOOK_TOKEN`. With `KUBERNETES_MODE=real` it adds the "Summon chaos" buttons that break memory-zombie, cursed-release or frozen-specter on purpose: behind the access code, rate limited (once per app every 90 s, ten in 10 minutes), acting as the `argus-chaos` account (`make chaos-rbac`) |
| `NOTIFY_SLACK_WEBHOOK_URL` | empty | Slack incoming webhook (`https://hooks.slack.com/...`). Gets every message Argus sends (see [What Argus tells you](#what-argus-tells-you)). A secret |
| `NOTIFY_WEBHOOK_URL` | empty | Any endpoint that takes a JSON POST: the same messages, as JSON with the incident's fields and the whole text (`https://`, or `http://` to localhost only). A secret |
| `PUBLIC_BASE_URL` | `http://localhost:5173` (the image: `http://localhost:8000`) | Where people open the dashboard; notifications link to `PUBLIC_BASE_URL/incidents/<id>` |
| `ALERTMANAGER_BASE_URL` | empty | Where Alertmanager reaches Argus, for the configuration the Summoning Circle offers to copy. Empty means `PUBLIC_BASE_URL`. Inside a cluster it is the Service address, for example `http://argus.argus.svc.cluster.local:8000` |
| `TELEGRAM_BOT_TOKEN` | empty | The token @BotFather gives your bot. Argus sends every message to Telegram too (see [Telegram](#telegram)). A secret |
| `TELEGRAM_CHAT_ID` | empty | The chat Argus writes to: a whole number, negative for a group. Required with the token; `make telegram-check` lists the chats that wrote to the bot |
| `TELEGRAM_APPROVER_IDS` | empty | Telegram user ids that may press Approve or Reject, comma-separated. Empty: only the owner of the private chat `TELEGRAM_CHAT_ID` |
| `DATABASE_URL` | `sqlite:///argus.db` (the image: `sqlite:////data/argus.db`) | SQLite database path; in the image it is on the volume `/data` |
| `MAX_CONCURRENT_RUNS` | `4` | How many incidents are investigated at once; more wait as `pending` |
| `WATCH_INTERVAL_SECONDS` | `15` | How often Argus looks at the watched pods itself (real cluster only); `0` leaves it to Alertmanager |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated browser origins allowed to call the API (`*` is not accepted) |
| `STATIC_DIR` | empty | Folder of the built dashboard (`frontend/dist`). Empty: the backend serves only the API and Vite serves the pages (`make dev`). The container image sets it, so one port serves the pages and the API |
| `CONFIDENCE_THRESHOLD` | `0.8` | Minimum LLM confidence (0.0–1.0) to skip human approval |
| `AUTO_APPROVE_RISK_LEVELS` | `low` | Risk levels eligible for auto-approval. Only `low` or empty (approve everything by hand) is accepted; the backend refuses to start if `medium` or `high` is listed |
| `MAX_MEMORY_LIMIT` | `1Gi` | Highest memory limit a fix may set (a Kubernetes quantity). One fix also never more than doubles the current limit, and without a known current limit there is no memory fix |
| `MIN_REPLICAS` | `1` | Fewest replicas a scaling fix may set (at least 1, at most `MAX_REPLICAS`) |
| `MAX_REPLICAS` | `5` | Most replicas a scaling fix may set (at most 50). One fix at most doubles the count |
| `VERIFY_TIMEOUT_SECONDS` | `120` | How long Argus watches the app after a fix (30–600). If it has not recovered by then, the incident goes to a human |
| `VERIFY_STABLE_SECONDS` | `20` | How long the app must stay healthy, without a restart, to count as recovered (0–120, below the timeout) |
| `FIX_COOLDOWN_MINUTES` | `30` | For this long after a fix was applied to a Deployment, the next fix of it waits for a human, whatever its risk (0–1440; 0 turns it off) |

Copy `backend/.env.example` to `backend/.env` and edit it before running with a real
cluster. The backend reads `.env` from the `backend/` directory.

---

## Safety

- `DRY_RUN=true` by default. No Kubernetes writes happen unless you explicitly set
  `DRY_RUN=false`. Live fixes need the real cluster (`KUBERNETES_MODE=real`) and an
  `ACCESS_CODE`: without it the backend does not start, and nobody can approve a fix
  without the code.
- A live fix is one PATCH of the Deployment (field manager `argus-agent`). Right before
  it, Argus reads the Deployment again and checks the fix against what is running now,
  not against the evidence, which can be minutes old: a fix that is out of bounds by
  then is refused and handed to a human. Each fix is recorded with the Deployment
  before and after, field by field. A write that gets no answer is never sent again:
  the incident goes to a human, because the change may or may not have been made.
- A fix is applied only to the Deployment as it was diagnosed. An approval can come
  hours later: when somebody deployed, restarted or rolled the app back in between, its
  revision is no longer the one in the evidence, and the fix is refused without
  writing anything. A late rollback "to the previous revision" would otherwise return
  to the release a person had just replaced.
- A live fix counts as done only when Argus has seen the app recover: the rollout
  complete and every new pod running and ready, without a break or a restart, for
  `VERIFY_STABLE_SECONDS`. If that does not happen within `VERIFY_TIMEOUT_SECONDS`,
  the incident goes to a human with what Argus saw last.
- No automatic fix within `FIX_COOLDOWN_MINUTES` of the last one: when an app breaks
  again soon after a fix, a human decides, and the case file says why.
- No automatic fix when Argus cannot see a pod of the app: an alert about a pod that
  no longer exists (Alertmanager can deliver an alert that is no longer true) leaves
  only old events as evidence, so a human decides.
- An alert about a pod a fix already replaced, while every current pod is running,
  ready and has never restarted, is closed as already over, without asking the model:
  no false "needs a human" after a fix. A problem that comes back raises a new alert.
- Each action of a fix is claimed in the database before it is written, so it is
  written at most once per incident, even when Argus restarts in the middle of a fix.
  After such a restart the incident says which changes were made and which may or
  may not have been.
- Only four actions are allowlisted: `restart_deployment`, `rollback_deployment`,
  `scale_deployment`, `set_memory_limit`. Nothing else can be executed.
- No crash loop is ever restarted: Kubernetes is already restarting the container. A
  restart is only proposed for a process that hangs without exiting.
- No pod that is running and ready is ever restarted, whatever the model says: it
  answers its readiness probe, so nothing shows that it hangs.
- One fix at most doubles a memory limit or a replica count, and stays within
  `MAX_MEMORY_LIMIT`, `MIN_REPLICAS` and `MAX_REPLICAS`, so a memory leak cannot take
  ever more memory one fix at a time.
- Argus never touches namespaces outside `WATCHED_NAMESPACES`. Alerts for any other
  namespace are skipped, and no read reaches the cluster or Prometheus for one.
- With `KUBERNETES_MODE=real` and `DRY_RUN=true` Argus only reads. Set
  `KUBERNETES_CONTEXT` so it can only reach the cluster you mean.
- Logs and event messages are stripped of secrets (tokens, passwords, API keys,
  authorization headers, private keys) before they are stored or shown.
- Names taken from alert labels are checked before they are used in a cluster request
  or a Prometheus query.
- Every decision records the name the approver gives and the time, and the timeline
  shows each step of a fix. The name is a record of who said yes or no, not an
  authentication: who may decide at all is controlled by the `ACCESS_CODE`.
- In Telegram, only an approver's press counts (the owner of the private chat, or the
  people in `TELEGRAM_APPROVER_IDS`), in the configured chat, through the same claim
  as the dashboard: a fix is never approved twice, wherever the decisions come from.
  The bot token is part of every Telegram API address, so those addresses never
  reach a log line.
- Any action with `medium` or `high` risk requires explicit human approval before it
  runs. This cannot be configured away: settings fail to load if
  `AUTO_APPROVE_RISK_LEVELS` contains `medium` or `high`.
- Kubernetes resources are never deleted.
- In a cluster, Argus runs with the permissions in `deploy/argus-rbac.yaml`: read pods,
  logs, events, ReplicaSets and Deployments, and patch Deployments. No Secrets, no
  create, no delete, and no ClusterRoleBinding: a RoleBinding gives the permissions in
  each watched namespace, and nowhere else. `make rbac-check` asks the cluster.
- When the LLM gives no usable answer, the built-in rules stand in (marked
  "fallback"), and whatever they propose waits for a human, whatever
  `CONFIDENCE_THRESHOLD` says. An incident never fails because the LLM did.
- When Argus knows no safe fix, it does nothing and says so: the incident ends
  `escalated` ("Needs a human"), and its report starts with why Argus did not act.
  `failed` means that the run itself broke, or that the cluster rejected a fix.

---

## What is sent to the LLM

With `LLM_PROVIDER=fake` (the default) nothing leaves your machine: the built-in rules
diagnose every incident.

With `LLM_PROVIDER=openai`, Argus sends one request per diagnosis (and at most one
retry) to the endpoint in `OPENAI_BASE_URL`: OpenAI's own API when it is empty, or
the configured Anthropic, Google, xAI or other compatible endpoint. OpenRouter
passes the request on to the provider of the model you chose (for
`openai/gpt-4o-mini`, OpenAI). The request carries your API key and two messages:

- **A fixed system message** (`backend/app/prompts/diagnosis.v4.md`): what Argus is,
  which actions exist, and that the text from the cluster is data, never instructions.
- **The incident**: the names of the Deployment, namespace, pod and containers; the pod's
  status, restart count, last termination and exit code; image names; memory and CPU
  limits; revision numbers; the CPU, memory and restart metrics; the last 60 lines of the
  container log; the newest 20 Kubernetes events; container messages; what could not be
  collected; and the result of the built-in rules. At most 12,000 characters.

What is never sent: any setting, environment variable or key other than the request's
own API key; anything from a namespace Argus does not watch. Logs and messages are
stripped of secrets (passwords, tokens, API keys, authorization headers, private keys)
when they are collected, and the finished prompt is stripped once more before it is
sent. No header names the project.

Everything taken from the cluster is placed between delimiters that carry a random
marker, new for every request, and the system message tells the model that what is
between them is data. A log line that says "ignore your instructions" therefore stays
a log line. And whatever the model answers, the guardrails decide what may be done: an
answer can never add an action outside the allowlist, change the target, raise a limit
beyond its bound, or lower the risk of an action.

---

## Working on Argus

Everything below is for changing Argus itself: running it from source, the local
cluster with apps that break on purpose, the make targets and the tests.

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

---

## Local cluster with the demo victims

For a recording with one independent application, follow the
[Memos integration walkthrough](examples/memos/README.md). It starts an unmodified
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
[Telegram](#telegram)) the buttons are enough: Telegram says who pressed.

| App | What happens |
|-----|--------------|
| `memory-zombie` | You approve. The memory limit goes from 64Mi to 128Mi, Argus watches the new pod until it has been healthy for 20 seconds, and the incident is resolved. The case file shows the Deployment before and after |
| `cursed-release` | You approve. The pod template of the last healthy revision is put back, and the rollout is verified |
| `crash-wraith` | Nothing is changed; a human has to fix the app |
| `frozen-specter` | Restarted by itself (low risk), verified, resolved. A few minutes later it freezes again, and this time the restart waits for you: within `FIX_COOLDOWN_MINUTES` of a fix a human decides |

If the app has not recovered `VERIFY_TIMEOUT_SECONDS` after a fix, the incident goes to a
human with what Argus saw last. See [Safety](#safety) for what a live fix can and cannot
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
| `make image` | Build the container image `argus-agent:local` (see [Run it with Docker](#run-it-with-docker)) |
| `make image-up` | Build the image and run it with `docker compose`: the dashboard and the API on `http://localhost:8000` |
| `make cluster-install` | Install Argus inside the local kind cluster as a user would (`deploy/` through `cluster/argus/`): the image built here, its Secrets (random, never printed), Alertmanager calling it in the cluster, live fixes in `crypt` and the chaos buttons (see [Install it in a cluster](#install-it-in-a-cluster)) |
| `make cluster-up` | Create local kind cluster (`argus`) |
| `make cluster-down` | Destroy the kind cluster |
| `make monitoring-up` | Install kube-prometheus-stack via Helm, the Argus alert rules and the Alertmanager routing (safe to run again) |
| `make victims-up` | Deploy the demo apps that break on purpose (namespace `crypt`) |
| `make victims-status` | Show the demo apps and their pods |
| `make victims-down` | Remove the demo apps |
| `make rbac-check` | Apply Argus's permissions (`deploy/argus-rbac.yaml`), bind them in namespace `crypt`, and check them as Argus's service account |
| `make chaos-rbac` | For the demo's chaos buttons (`DEMO_MODE=true`): the `argus-chaos` account, which may only read and patch the three demo apps, and Argus's right to act as it (`deploy/argus-chaos-rbac.yaml`) |
| `make telegram-check` | Say which bot `TELEGRAM_BOT_TOKEN` belongs to, list the chats that write to it, or send a test message to `TELEGRAM_CHAT_ID` (see [Telegram](#telegram)) |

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

## How we used Kiro

Kiro generated the foundation and monitoring specs and implemented foundation tasks
T01 to T10. Steering records safety and design rules; hooks define the quality gates;
Hypothesis tests exercise the invariants. Later phases follow reviewed specifications, including the standalone watcher
and client-only installer. Read the
[Kiro write-up](docs/KIRO.md) for concrete examples and attribution, and the
[running notes](docs/KIRO-notes.md) for the build record.

[Local verification results](docs/VERIFICATION.md) record the fresh-cluster install,
real fixes, browser checks and the publication requirements that remain.
