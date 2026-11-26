# Install and connect Argus

[Back to the project](../README.md) · [Telegram demo](../examples/memos/TELEGRAM-DEMO.md)

## Configure the hosted workspace

The Argus operator configures one Clerk application. Enable sign-up in Clerk.
If Organizations are enabled, allow personal accounts so a customer can sign up
with their own email. The hosted workspace uses the verified Clerk user ID.

For a local check, save these variables in the ignored `frontend/.env.development.local` file:

```dotenv
VITE_ARGUS_PUBLIC_SITE=1
VITE_CLERK_PUBLISHABLE_KEY=
CLERK_SECRET_KEY=
ARGUS_APP_ORIGIN=http://localhost:5175
DATABASE_URL=
```

Fill the two keys from the same Clerk Development instance. Set `DATABASE_URL`
to a pooled Neon connection string for the `argus_runtime` database role on a
development branch. Apply the SQL files in `frontend/server/migrations/` in order
as the database owner over a direct connection, then enable login and assign a
password to `argus_runtime` through your database administration tools. Use a
different runtime password on each branch. Run
`npm run dev -- --host localhost --port 5175 --strictPort` from `frontend` and open
`http://localhost:5175/sign-up`. After signing in, `/dashboard` checks the Clerk
session and opens the workspace for that user's verified identity. Choose
**Connect a cluster**, download the linked install file, and apply it with the
commands shown on screen. The agent reports over HTTPS and keeps its full incident
history in its Kubernetes volume. The hosted workspace shows current apps and up
to 50 recent incident summaries. Telegram approvals are performed by the agent.

On Vercel, set the two keys, `ARGUS_APP_ORIGIN` and `DATABASE_URL` in the deployment
environment. Use the production branch's restricted role for production traffic.
For a Clerk Development demo on Vercel, set `ARGUS_DEMO_DATABASE_URL` to a separate
Neon branch's pooled runtime connection. Set `VITE_ARGUS_AGENT_IMAGE` to the
release image that customers' clusters should pull. To use the hosted site's image
address, set the server-side `ARGUS_REGISTRY_OWNER` to the GitHub Packages owner
of the public `argus-agent` image. On the current site, the image address is
`argusagent.vercel.app/argus-agent:<release-tag>`. Verify an anonymous pull before
making a new tag the installer default.
Keep `CLERK_SECRET_KEY` and `DATABASE_URL` server-side. Use the exact origin of the
deployed site, including `https://`, and a Clerk Production instance and an owned
domain for live customer authentication. Vercel's `vercel.app` address can use a Clerk
Development instance for a test. [Clerk's Vercel guide](https://clerk.com/docs/guides/development/deployment/vercel)

## Install a self-hosted dashboard

The landing page ends with **Connect your cluster** at `/#connect`; the dashboard's
Connect link leads there too. The old `/connect` address redirects to this section.
Choose namespaces, a diagnosis provider, and an optional notification channel.
Supply your Clerk publishable key, the ID of your Clerk organization, and the
direct connection string for a dedicated Neon database. Sign-in uses Clerk's
version 2 session tokens and organization membership. Use a development Clerk
instance for local port-forwarding. Use a production Clerk instance with the
dashboard's HTTPS domain for remote access.

Download `argus-install.yaml`. The page generates it on your device. The database
URL and notification credentials go into the Kubernetes Secret. Keep the file
private. Connect defaults to `argus-agent:local`. Build it from the repository and
load it into a kind cluster, or choose an image your cluster can pull under
**Advanced**. Each watched namespace must already exist. Replace `<your-context>`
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

For a local install, open **http://localhost:8000/dashboard** after starting the
port-forward. For remote access, route an HTTPS domain to this installation and
enter that origin in Connect. Leave it blank if using a port-forward. Notifications
omit dashboard links when the field is blank.

Sign in and select your Clerk organization. Each installation watches its
configured namespaces and uses a dedicated database. Members can view applications
and cases. Organization admins can approve dashboard actions. Each case identifies
its namespace, Deployment and pod. The
public demo does not collect customers' incidents. Start in dry run. To enable real fixes,
change `DRY_RUN` to `"false"` in the file, apply it again and run
`kubectl --context <your-context> -n argus rollout restart deployment/argus`.
Persistent problems that were only simulated are investigated afresh; their previous
approvals never carry over. Existing SQLite databases keep their local history.
Treat a new Neon connection as a fresh installation until incident history and
paused runs have been migrated and verified.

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
`ghcr.io/<repository-owner>/argus-agent:<version>`. Select that image under
**Advanced** if you prefer to pull it. For installs without registry credentials,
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
[this demo guide](../examples/memos/TELEGRAM-DEMO.md): the first problem is repaired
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
