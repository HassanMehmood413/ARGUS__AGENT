# Design Document: the haunted dashboard

## Overview

The dashboard keeps its routes and its data flow (the list first, then the event
stream, then a refresh per change) and gains three backend endpoints and four pages:

| Route | Page | What it answers |
|---|---|---|
| `/dashboard` | The graveyard | Is anything wrong, and does anything need me? |
| `/incidents` | Case files | What happened before? |
| `/incidents/:id` | The case file | What happened, what did Argus do, what does it want? |
| `/setup` | The Summoning Circle | Is Argus connected to everything it needs? |

The chaos panel sits on the graveyard, only in the demo.

**Visual system.** The landing page's three colours turned to night (the owner's
choice): the page is ink (#0c0a09), cards are a lighter ink (#1c1917), text is white
with greys of the same stone family, and orange is the one accent. The tokens are the
landing page's own names (`background`, `card`, `border`, `muted-foreground`, `faint`,
`signal`), redefined under `data-theme="night"` in `index.css`, so the same classes
serve both pages.

| Token | Night value | Contrast on ink / on a card |
|---|---|---|
| `foreground` | #fafaf9 | 19:1 / 17:1 |
| `muted-foreground` | #a8a29e | 7.8:1 / 6.9:1 |
| `faint` | #8f8984 | 5.7:1 / 5.1:1 |
| `signal` | #fb923c (text, icons, rings) | 8.7:1 / 7.7:1 |
| `signal-ink` | #fdba74 (small orange text) | 11:1 / 9.9:1 |

A filled orange button carries ink text (8.7:1). Geist, Geist Mono, Lucide icons.

**The graveyard.** One tombstone per app: an arched card with the state's icon in a
circle, the app's name, the state in words and one line of detail. The theme is in the
shapes, not in more colours:

| Grave state | Icon | Words | Tone |
|---|---|---|---|
| `healthy` | Flame (a lit candle) | Healthy | calm |
| `resolved` | CircleCheck | Fixed | calm |
| `starting` | LoaderCircle | Starting | calm |
| `investigating` | FileSearch (reading the evidence) | Investigating | active |
| `fixing` | Wrench | Applying fix | active |
| `verifying` | ScanEye | Checking the fix | active |
| `awaiting_approval` | Stamp (the seal) | Needs your approval | attention |
| `needs_human` | Hand | Needs a human | broken |
| `crash_loop` | Skull (the undead rising) | Crash loop | broken |
| `out_of_memory` | MemoryStick | Out of memory | broken |
| `bad_release` | PackageX | Bad release | broken |
| `not_responding` | Snowflake (the frozen candle) | Not responding | broken |
| `unhealthy` | TriangleAlert | Unhealthy | broken |

`unhealthy` is any other broken pod (a bad config, a pod the scheduler cannot place, a
failed pod); its detail names the pod's status.

- calm: grey icon, quiet border.
- active: orange icon; the owl's eyes open above the grave, whatever Argus is doing,
  and a slow ring turns around the icon.
- attention: an orange seal, an orange border and the "Review fix" button. Only this
  state fills anything with orange, so the eye goes there first.
- broken: white icon with an orange outline, and fog rising from the ground; the fog
  is thicker the more severe the incident (critical, high, medium, low).
- not responding adds frost: a cold, dotted veil over the grave.

**Motion.** The owl's eyes blink, the ring of an active grave turns, the fog drifts
slowly; nothing else moves. With reduced motion all of it stands still and the state
stays readable from the icon and the words.

## Architecture

```text
backend/app/
  integrations/kubernetes*.py  list_deployments(namespace): one more guarded read
  api/apps.py                  GET /api/v1/apps: the graveyard, cached 3 s
  graveyard.py                 grave_state(): pods + latest incident → state, detail
  api/status.py                GET /api/v1/health/components: the Summoning Circle
  demo/chaos.py                ChaosClient and the recipes; not in the ACTIONS registry
  api/chaos.py                 GET/POST /api/v1/chaos: DEMO_MODE only
frontend/src/
  components/dashboard/        AppShell, Graveyard, Grave, Legend, CaseFile, Timeline,
                               ConfidenceMeter, RitualDialog, SummoningCircle,
                               ChaosPanel, CaseFiles
  state/IncidentsProvider.tsx  one coalesced refresh per burst of events; bounded list
  state/useApps.ts             the graveyard: polled every 10 s while the page is seen
```

- The grave state is computed by the backend (`app/graveyard.py`), so one function
  decides it, Hypothesis can test it, and the browser only draws it.
- `list_deployments` follows the client rules of steering `tech.md`: a final read with
  the namespace guard; the real client makes one list call; the fake client returns
  its demo apps; the base class builds the list from ReplicaSets and Deployments, so
  test doubles keep working.
- The apps endpoint caches each namespace's cluster reads for 3 seconds behind a lock:
  ten open dashboards cost the cluster one read per namespace every 3 seconds.
- The component checks live at `/api/v1/health/components` rather than in
  `/api/v1/health`, so the health check a container platform calls stays instant.
- Chaos is built once at startup, only when `DEMO_MODE=true` and
  `KUBERNETES_MODE=real`, and kept in `app.state.chaos`, never in the agent's
  `Clients`. It acts as its own account, `argus-chaos`, by impersonation: that
  account's Role may only get and patch the three demo apps, and Argus may act as it
  and as no one else (`deploy/argus-chaos-rbac.yaml`, `make chaos-rbac`). Its field
  manager, `argus-chaos`, tells its writes apart from Argus's in the Deployment's
  history.

## Components and Interfaces

### `GET /api/v1/apps`

```json
{
  "apps": [{
    "name": "memory-zombie", "namespace": "crypt",
    "state": "awaiting_approval",
    "detail": "Wants to raise its memory limit (medium risk)",
    "severity": "high",
    "replicas": 1, "readyReplicas": 0, "restarts": 4, "victim": true,
    "incident": {"id": "…", "status": "awaiting_approval", "severity": "high",
                 "proposedAction": "set_memory_limit", "risk": "medium",
                 "createdAt": "…", "updatedAt": "…"}
  }],
  "problems": [{"namespace": "payments", "message": "Argus may not read this namespace. Bind the argus-agent ClusterRole there with a RoleBinding (see deploy/argus-rbac.yaml)."}],
  "checkedAt": "…"
}
```

`severity` drives the fog: the incident's severity while Argus works on it or after it
was handed to a human, `high` for any other broken app, `null` for a calm grave. The
detail is one line of at most 100 characters; when it quotes the model, an em dash
becomes a comma.

### `GET /api/v1/incidents?limit=50`

Newest first, `limit` from 1 to 500, default 100. The dashboard asks for 50; the case
files page asks for 200.

### `GET /api/v1/health`

Gains `confidenceThreshold` (`CONFIDENCE_THRESHOLD`, 0 to 1): the line the case file's
confidence meter draws, under which Argus never fixes anything by itself.

### `GET /api/v1/health/components`

```json
{
  "checkedAt": "…",
  "kubernetes": {"mode": "real", "ok": true,
                 "namespaces": [{"namespace": "crypt", "ok": true, "message": "5 apps",
                                 "apps": ["crash-wraith", "…"]}]},
  "prometheus": {"ok": true, "message": "Answered in 18 ms.", "address": "http://localhost:9090"},
  "llm": {"ok": true, "provider": "openai", "model": "openai/gpt-4o-mini",
          "message": "The last diagnosis came from the model."},
  "notifications": {"slack": false, "webhook": false, "telegram": true, "telegramApprovals": true},
  "alertmanagerSnippet": "route:\n  routes:\n    - receiver: argus\n      continue: true …"
}
```

The model is never called by a check: it costs money. Its status says how it is set
up and whether the last diagnosis came from the model or fell back to the rules.
Prometheus is asked `vector(1)`, timed, within 3 seconds; a failure is said from its
kind only, because an error's text can carry the URL. The address is shown without
user, password or query. The cluster is read through the graveyard's 3-second cache,
and the whole answer is kept for 10 seconds.

The Alertmanager snippet routes a copy of the watched namespaces' alerts to Argus
(`continue: true`, so they still go where they went before), to
`ALERTMANAGER_BASE_URL` (or `PUBLIC_BASE_URL`) `/api/v1/webhooks/alertmanager`, with
`<WEBHOOK_TOKEN>` where the token goes when one is set. It sends only Argus's own
alerts (`alertname =~ "Argus.+"`): the stack's general alerts about the same pods
would open a second incident for one problem. Its two inhibit rules hold back the
general Argus alerts of a container a specific one already describes.

`alertRules` is the PrometheusRule with Argus's five alert rules for the watched
namespaces (`app/alerting/`: one template, `__NAMESPACES__` filled in). It carries
`release: kube-prometheus-stack`, the label a default install of the chart selects.
The demo cluster's rules (`cluster/monitoring/argus-alert-rules.yaml`) are the same
rules for namespace crypt; `tests/test_alerting.py` keeps them equal. Namespace names
are checked at startup (RFC 1123 labels), so nothing else can reach either file.

### `GET /api/v1/chaos` and `POST /api/v1/chaos/{app}`

`GET` lists the recipes with what each does and how long until it may run again.
`POST` breaks one victim and answers 202 with what it did. Errors: 404 outside the
demo, 409 without a real cluster or when the app is already broken that way, 403 for
an app that is not a victim or a namespace that is not watched, 400 for an app without
a recipe, 429 with `Retry-After` when rate limited, and the access code's 401.

| App | Recipe | The patch |
|---|---|---|
| memory-zombie | Memory leak | container `app` memory limit 64Mi |
| cursed-release | Cursed release | container `app` image `busybox:2.0-cursed` (does not exist; the same as `cluster/victims/broken/`) |
| frozen-specter | Freeze now | container `app` env `FREEZE_REQUESTED_AT` = now |

Rate limits: once per app every 90 seconds, and ten times in total every 10 minutes.

### Frontend

- `AppShell`: the owl, the three pages, the live dot, the mode in words ("Live: fixes
  are applied", "Dry run: nothing is changed", "Demo") and the access code behind an
  "Unlock" button when it is needed.
- `Graveyard`: summary, the approval strip, the graves, the legend, the latest case
  files, the chaos panel.
- `CaseFile`: header, the decision, what Argus found, the fix, the timeline, the
  evidence, the report. The report's Markdown is drawn as text (headings, lists,
  bold, code), never as HTML. Prose the model wrote is shown without em dashes (a
  comma reads the same); logs and Kubernetes events are shown exactly as they are.
- `RitualDialog`: "Review the fix", with "Seal the ritual" and "Banish" and the plain
  meaning of each; the keyboard stays inside while it is open and returns to where it
  was when it closes.
- `SummoningCircle`: the checks, the mode, namespaces and apps, the snippet, and
  "Test Argus" (the former "Summon test incident").

## Data Models

No new tables. `PodInfo` gains `started_at`, the time its container last started,
read from the container status: a pod that is running but not ready for more than 30
seconds is "Not responding"; before that it is "Starting". A container that
Kubernetes restarted after a crash counts as recovered only once it has run for 60
seconds: Kubernetes says `CrashLoopBackOff` only while it waits to restart the
container, then runs it again for a moment, and its readiness check can even pass
before the next crash (seen on the kind cluster with memory-zombie). Until then the
grave stays "Crash loop" or "Out of memory". A fix replaces the pod, and the new pod
has no crash behind it, so a fixed app is healthy at once. `PodInfo` also gains
`terminating` (its deletion has begun): the graveyard leaves such pods out, because
after a restart or a rollback the old pods linger for up to 30 seconds and say nothing
about the app as it is now.

"Fixed" is said only of a fix that was really applied (an action of the incident with
status `applied`). An incident closed because nothing was wrong (an alert that was
already over) or after a dry run fixed nothing, and its app is simply healthy.

The approval dialog belongs to one incident: a second request for approval never
replaces a dialog that is open (the person could approve the wrong fix), and the name
and reason typed for one incident never carry over to the next.

## Correctness Properties

### Property 1: One state per app, by the precedence of R1.3

For any pods and any latest incident, `grave_state` returns exactly one state, an
open incident always decides first, and a broken pod is never shown as healthy or
fixed.

**Validates: Requirements 1.3**

### Property 2: Chaos touches only victims in watched namespaces

For any Deployment, namespace and labels, chaos patches only when the namespace is
watched and the label `argus.dev/victim` is `"true"`, never deletes, and never runs
more often than its rate limits allow.

**Validates: Requirements 4.2, 4.3**

### Property 3: The snippet never carries the token

For any `WEBHOOK_TOKEN`, the Alertmanager snippet contains a placeholder and not the
token.

**Validates: Requirements 3.3**

## Error Handling

- A namespace that cannot be read is reported in `problems` with a sentence a person
  can act on; the other namespaces are still shown.
- A failed component check is a red line on the page with the reason, never an error
  page; a check that takes too long reports that it timed out.
- A refused chaos request shows the server's sentence next to its button.
- The dashboard says "Reconnecting" while the event stream is down and catches up when
  it is back, as before.

## Testing Strategy

| Test file | What it covers |
|---|---|
| `backend/tests/test_graveyard.py` | grave states and details; Property 1 (Hypothesis) |
| `backend/tests/test_apps_api.py` | the apps endpoint, the cache, unreadable namespaces, the incident limit |
| `backend/tests/test_status_api.py` | component checks, cache, no model call; Property 3 |
| `backend/tests/test_chaos.py` | recipes, guards, rate limits, DEMO_MODE; Property 2 |
| `frontend/src/components/dashboard/*.test.tsx` | the graveyard, the legend, the case file, the dialog, the Summoning Circle, the chaos panel |
| `frontend/src/App.test.tsx` | the routes, live updates and the approval flow, as before |
