# Install and connect Argus

[Back to the project](../README.md) · [Telegram demo](../examples/memos/TELEGRAM-DEMO.md)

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
