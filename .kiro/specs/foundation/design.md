# Design Document

## Overview

Foundation is the first phase of Argus Agent: the whole project skeleton, connected end
to end, with every layer stubbed but wired together. An Alertmanager webhook creates an
incident; a LangGraph agent investigates it with fake Kubernetes data and a fake LLM,
proposes an allowlisted fix, pauses for a human when the fix is risky, "applies" it in
dry-run mode, and writes a report; a React dashboard follows along over Server-Sent
Events.

Nothing in this phase talks to a real cluster or a real LLM, and no real fix is applied.
What is real from day one is the safety model — dry-run by default, a namespace
allowlist, an action allowlist, and mandatory human approval for medium and high risk —
because later phases only swap the stubs for real integrations.

**Changed by Phase 2.** This document describes the Foundation phase as it was built.
Phase 2 (`.kiro/specs/phase-2-monitoring/`) changed the points below; for them the
Phase 2 spec describes the code as it is today.

- "Kubernetes client": `KubernetesClient` is now an interface with a fake and a real
  implementation, and has the reads `get_pod_logs_previous`, `get_deployment` and
  `get_replicasets`. Clients are built once at startup and passed to the agent runs.
- "The four victims": the fake data now has the shape a real cluster reports. A
  crash-looping pod has phase `Running`; what the table calls the pod phase is the pod
  **status**. `cursed-release` has two pods, one per revision.
- "Incident JSON": `evidence` also carries the pod status, container and exit code, the
  Deployment with its revisions, metrics and the log source; the log tail is 200 lines,
  with secrets redacted.
- `GET /api/v1/health` also returns `kubernetesMode`.

**Changed by Phase 3.** Phase 3 (`.kiro/specs/phase-3-analyzer/`) changes these points:

- Incident status `escalated`: a run that ends with no fix and a workload that is not
  healthy is `escalated` ("Needs a human"), not `failed`. `failed` now means only that
  the run itself broke. The tables "Terminal status per path" and the rules below it
  are updated in place.
- The Diagnosis gains `escalate` and `escalationReason`; an `escalated` event carries
  the reason; `GET /api/v1/health` also returns `llmModel`.
- Manual-trigger scenarios: `crash_loop` (crash-wraith) is no longer restarted. It
  exits by itself, so it ends `escalated` with no fix. The scenario that shows an
  automatic low-risk restart is `not_responding` (frozen-specter, the fifth victim).
  A memory fix at most doubles the limit: memory-zombie gets 128Mi, not 256Mi.
- "Alertmanager webhook": optional bearer token (`WEBHOOK_TOKEN`); duplicates are
  matched by alert occurrence (fingerprint and start time) and by Deployment.

### Directory layout

```
argus-agent/
├── .kiro/
│   ├── specs/foundation/        # requirements.md, design.md, tasks.md
│   ├── steering/                # product.md, tech.md, structure.md,
│   │                            # git-workflow.md, roadmap.md
│   └── hooks/                   # ruff-on-save.json, quality-gate-after-task.json
├── .github/workflows/ci.yml     # T20
├── docs/KIRO-notes.md           # running log for the Kiro write-up
├── backend/
│   ├── pyproject.toml
│   ├── uv.lock                  # tracked: every clone installs the same versions
│   ├── .python-version          # 3.11
│   ├── .env.example
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py
│   │   ├── config.py
│   │   ├── schemas.py           # CamelModel: snake_case in Python, camelCase in JSON
│   │   ├── api/
│   │   │   ├── __init__.py
│   │   │   ├── deps.py          # SessionDep, SettingsDep (settings from app.state)
│   │   │   ├── schemas.py       # request and response models
│   │   │   ├── incidents.py     # REST routes + /decision endpoint
│   │   │   ├── webhooks.py      # POST /api/v1/webhooks/alertmanager
│   │   │   ├── stream.py        # SSE route + broadcaster
│   │   │   └── agent.py         # run_agent / resume_agent (background tasks)
│   │   ├── agents/
│   │   │   ├── __init__.py
│   │   │   ├── state.py
│   │   │   ├── graph.py
│   │   │   ├── evidence.py      # Evidence model and builder
│   │   │   ├── diagnosis.py     # Diagnosis model, IncidentContext, prompt rendering
│   │   │   ├── patterns.py      # rule-based diagnosis (drives FakeLLM)
│   │   │   └── nodes/
│   │   │       ├── __init__.py
│   │   │       ├── collect_evidence.py
│   │   │       ├── analyze.py
│   │   │       ├── propose_fix.py
│   │   │       ├── await_approval.py
│   │   │       ├── apply_fix.py
│   │   │       └── summarize.py
│   │   ├── integrations/
│   │   │   ├── __init__.py
│   │   │   ├── kubernetes.py
│   │   │   ├── prometheus.py    # later phase — not created in Foundation
│   │   │   └── llm.py
│   │   ├── actions/
│   │   │   ├── __init__.py
│   │   │   └── registry.py
│   │   └── db/
│   │       ├── __init__.py
│   │       ├── models.py
│   │       ├── session.py       # engine, schema-version guard, reset_db
│   │       └── reset.py         # `make db-reset`
│   └── tests/
│       ├── conftest.py          # isolation: temp cwd, clean env, temp database
│       ├── test_config.py
│       ├── test_db.py
│       ├── test_llm.py
│       ├── test_kubernetes.py
│       ├── test_diagnosis.py
│       ├── test_actions.py
│       ├── test_agent_graph.py
│       ├── test_api.py
│       ├── test_agent_runner.py
│       ├── test_stream.py
│       └── test_e2e.py          # T14
├── frontend/
│   ├── package.json             # package-lock.json is tracked
│   ├── vite.config.ts           # dev proxy /api → backend; Vitest config
│   ├── tsconfig.json
│   ├── index.html
│   └── src/
│       ├── main.tsx
│       ├── App.tsx              # page frame, routes, approval dialog
│       ├── index.css            # Tailwind + graveyard theme tokens (@theme)
│       ├── api/
│       │   └── client.ts        # fetch wrappers + EventSource
│       ├── state/
│       │   └── IncidentsProvider.tsx   # list first, then SSE; re-fetch on events
│       ├── lib/
│       │   └── format.ts        # plain-language labels, pod status icons
│       ├── components/
│       │   ├── GraveyardDashboard.tsx
│       │   ├── GraveCard.tsx
│       │   ├── ArgusEyes.tsx
│       │   ├── ApprovalModal.tsx
│       │   ├── IncidentDetail.tsx      # the incident "case file"
│       │   ├── SummonControl.tsx       # "Summon test incident"
│       │   └── Badges.tsx              # status and risk badges
│       ├── test/                # Vitest setup and fixtures
│       └── types/
│           └── incident.ts      # mirrors "Incident JSON" below
├── cluster/
│   ├── kind-config.yaml         # kind cluster "argus" (kubectl context kind-argus)
│   ├── monitoring/
│   │   └── prometheus-values.yaml
│   └── victims/                 # namespace "crypt", label argus.dev/victim: "true"
│       ├── 00-namespace.yaml    # "00-" so it is applied before the Deployments
│       ├── healthy-ghost.yaml
│       ├── memory-zombie.yaml
│       ├── crash-wraith.yaml
│       ├── cursed-release.yaml  # revision 1, healthy
│       └── broken/
│           └── cursed-release.yaml   # revision 2, image that does not exist
├── scripts/
│   └── seed_incident.py         # POST a fake alertmanager payload for manual testing
├── Makefile
├── LICENSE
└── README.md
```

---

## Architecture

```
Alertmanager ──POST /webhooks/alertmanager──▶ FastAPI ──creates──▶ Incident (SQLite)
                                                 │
                                    background task: run_agent
                                                 │
                                                 ▼
                                   LangGraph agent (checkpointed in SQLite)
                                                 │  writes incident, then publishes event
                                                 ▼
                                   Broadcaster ──SSE /stream──▶ React dashboard
                                                                      │
                 FastAPI ◀──POST /incidents/{id}/decision─────────────┘
                    │
       background task: resume_agent ──▶ continues the paused graph
```

One `Settings` object flows through all of it: `create_app(settings)` stores it on
`app.state.settings`, routes read it from there, and they hand it to `run_agent` /
`resume_agent`, which pass it to `build_graph(settings, checkpointer)`. Nodes never read
the environment.

### Agent graph

```
              ┌──────────────────┐
              │ collect_evidence  │  reads fake pod list, logs, k8s events
              └────────┬─────────┘
                       │
              ┌────────▼─────────┐
              │     analyze      │  calls LLMProvider.analyze(), sets confidence
              └────────┬─────────┘
                       │
              ┌────────▼─────────┐
              │   propose_fix    │  picks action from registry, sets risk
              └────────┬─────────┘
                       │
           ┌───────────┴───────────┐
  auto-approve?                needs approval?
  confidence >= threshold      (any other case)
  AND risk in auto_levels
           │                       │
  ┌────────▼────────┐   ┌──────────▼──────────┐
  │   apply_fix     │   │   await_approval     │  LangGraph interrupt
  └────────┬────────┘   └──────────┬──────────┘
           │                       │
           │            ┌──────────┴──────────┐
           │         approved?             rejected?
           │            │                      │
           │   ┌────────▼────────┐             │
           │   │   apply_fix     │             │
           │   └────────┬────────┘             │
           │            │                      │
           └────────────┴──────────────────────┘
                                │
                       ┌────────▼─────────┐
                       │    summarize     │  terminal node on ALL paths
                       └──────────────────┘
```

### Routing rule (from `propose_fix`)

```
auto_approve = may_auto_apply(state["proposed_actions"], state["confidence"], settings)

may_auto_apply(actions, confidence, settings) is True only when
    actions is not empty
    and for EVERY action:
        action["name"] is in the ACTIONS allowlist
        and effective_risk(name, declared_risk) == "low"   # registry wins; a proposal
                                                           # may raise risk, never lower it
        and that risk is in settings.AUTO_APPROVE_RISK_LEVELS
        and confidence >= settings.CONFIDENCE_THRESHOLD

→ "summarize"        if nothing was proposed (no fix to apply, nothing to approve)
→ "apply_fix"        if auto_approve
→ "await_approval"   otherwise
```

Auto-approve requires EVERY proposed action to pass the risk check. A single
medium- or high-risk action in the list forces human approval, regardless of
confidence. No other condition may bypass `await_approval`.

### From evidence to proposed actions

```
collect_evidence  →  Evidence   pod state, log tail, events, warnings
analyze           →  Diagnosis  root cause, category, confidence, cited evidence,
                                suggested actions
propose_fix       →  proposed_actions
```

A `Diagnosis` is a claim, not an instruction. `propose_fix` keeps only allowlisted
action types, copies each risk from the registry, and forces the target to the
incident's own Deployment and namespace; a diagnosis can say what to do, never where.
`evidence_refs` lists the signals behind the conclusion (for example
`last termination reason: OOMKilled`), so the person approving can check it at a glance
and the report can show it.

`app/agents/patterns.py` recognises the failures with unmistakable signatures, most
specific first: OOM, a release that cannot start, a crash loop, a healthy pod. It drives
`FakeLLM`, supplies category and actions for providers that only return free text, and
becomes the hint and the fallback for the real LLM in Phase 3.

`may_auto_apply` lives in `app/actions/registry.py` and is the single source of truth:
the router calls it, and `apply_fix` calls it again before executing anything (unless
`decision == "approved"`), raising `ApprovalRequiredError` otherwise.

### Pausing and resuming at `await_approval`

The graph is compiled with `interrupt_before=["await_approval"]`. When routing picks
`await_approval`, the run stops before that node and the state is checkpointed. The
runner then sets the incident to `awaiting_approval` and publishes the
`awaiting_approval` event.

The `/decision` endpoint starts `resume_agent`, which:

1. Loads the checkpoint for `thread_id=incident_id` and refuses unless the run is
   paused before `await_approval`.
2. Calls `graph.aupdate_state(config, {decision, decision_reason})`.
3. Continues with `graph.astream(None, config)` — the input MUST be `None`.

Then:
- `decision == "approved"` → routes to `apply_fix`
- `decision == "rejected"` → routes directly to `summarize`

Passing a state dict as input to a paused thread does not resume it: LangGraph treats
it as a new run, restarts from `collect_evidence`, and pauses again with nothing
applied.

### Dry-run behavior in `apply_fix`

`apply_fix` calls `execute_action(...)`. When `DRY_RUN=true`, `execute_action` returns
`{"status": "dry_run", "message": "would restart_deployment crash-wraith in crypt"}`
without contacting the Kubernetes client. The node treats this as success, sets the
incident status to `"resolved"`, and passes to `summarize`.

When `DRY_RUN=false`, `execute_action` dispatches to the `KubernetesClient` write
method, which raises `NotImplementedError` in this phase ("real writes arrive in
Phase 4"). The run fails; it is never reported as resolved.

### Checkpointing

Every node persists state via `langgraph-checkpoint-sqlite` (`argus.db`). The
`thread_id` is `incident_id`. When the server restarts, the `/decision` endpoint
reconstructs the graph, loads the checkpoint by `thread_id`, and resumes from the
interrupted `await_approval` node.

The incident table and the checkpoints share one SQLite file. The checkpointer commits
through the event loop, so the runner performs its own incident writes on a worker
thread (`asyncio.to_thread`); a blocking write on the loop thread would deadlock until
SQLite reports "database is locked".

### Frontend state machine

```
mount
 ├─ fetch GET /api/v1/incidents → populate cards (catches incidents from before connect)
 ├─ "Summon test incident" → POST /api/v1/incidents {scenario}
 ├─ open a card → detail view: GET /api/v1/incidents/{id} and .../{id}/events
 └─ open EventSource /api/v1/stream, handle every event in `onmessage` by `type`
      ├─ node_entered(incident_id)   → set investigating=incident_id (shows ArgusEyes)
      ├─ fix_proposed                → update card with proposed action + risk
      ├─ awaiting_approval           → open ApprovalModal for that incident_id
      ├─ fix_applied                 → re-fetch incidents
      ├─ report_written              → re-fetch incidents, close ApprovalModal
      ├─ error                       → re-fetch incidents, clear investigating
      └─ any event                   → re-fetch incidents
```

Agent events are unnamed SSE messages: use `onmessage`, not
`addEventListener("<type>")`. The backend updates the incident before publishing, so
the re-fetch always returns the state the event describes.

`ApprovalModal` calls `POST /api/v1/incidents/{id}/decision` with `{approved, reason}`.

---

## Components and Interfaces

### API surface

| Method | Path                                | Description                                              |
|--------|-------------------------------------|----------------------------------------------------------|
| GET    | /healthz                            | liveness probe → `{"status": "ok"}`                     |
| GET    | /api/v1/incidents                   | list all incidents, newest first                         |
| GET    | /api/v1/incidents/{id}              | single incident detail                                   |
| POST   | /api/v1/incidents/{id}/decision     | `{approved: bool, reason?: string}` → approve or reject |
| GET    | /api/v1/stream                      | SSE stream of agent events                               |
| POST   | /api/v1/webhooks/alertmanager       | Alertmanager webhook → creates incident + starts agent   |

All JSON responses use camelCase (`alias_generator=to_camel`).

### Follow-up endpoints and fields (tasks T15–T19)

This is the contract the frontend (T11, T12) is built against. The backend parts land
in T15–T19; until a task is ticked in tasks.md its endpoint may not exist yet.

| Method | Path                               | Description                                                   |
|--------|------------------------------------|---------------------------------------------------------------|
| POST   | /api/v1/incidents                  | manual trigger ("Summon test incident") → `201` + incident    |
| GET    | /api/v1/incidents/{id}/events      | stored event timeline, oldest first                           |
| GET    | /api/v1/health                     | status and safe configuration summary                         |

**`POST /api/v1/incidents`**

```
Body (all optional): { "scenario": "crash_loop" | "oom" | "bad_release", "namespace": "crypt" }
Defaults: scenario = "crash_loop", namespace = first entry of WATCHED_NAMESPACES.

201 → the incident (status "pending"); the agent run starts in the background.
403 → namespace is not in WATCHED_NAMESPACES.
422 → unknown scenario.
```

| Scenario      | Target          | What happens                                                        |
|---------------|-----------------|---------------------------------------------------------------------|
| `crash_loop`  | crash-wraith    | restart proposed (low risk) → applied automatically → `resolved` (Phase 3: no fix → `escalated`) |
| `oom`         | memory-zombie   | memory limit proposed (medium risk) → `awaiting_approval`           |
| `bad_release` | cursed-release  | rollback proposed (medium risk) → `awaiting_approval`               |

**Incident JSON** (all endpoints that return an incident)

```json
{
  "id": "5f0c…",
  "podName": "memory-zombie",
  "namespace": "crypt",
  "deploymentName": "memory-zombie",
  "source": "manual",
  "status": "awaiting_approval",
  "severity": "high",
  "proposedAction": "set_memory_limit",
  "risk": "medium",
  "confidence": 1.0,
  "decision": null,
  "decisionReason": null,
  "report": null,
  "evidence": {
    "pod": {
      "name": "memory-zombie-6b474476c4-m7xqz",
      "namespace": "crypt",
      "phase": "CrashLoopBackOff",
      "restartCount": 7,
      "image": "memory-zombie:1.0",
      "node": "argus-control-plane",
      "lastTerminationReason": "OOMKilled",
      "labels": { "app": "memory-zombie" }
    },
    "logs": "…last lines of the container log…",
    "events": [
      { "reason": "OOMKilling", "message": "…", "count": 7, "type": "Warning",
        "firstTime": "2026-10-31T00:00:00+00:00", "lastTime": "2026-10-31T00:05:00+00:00" }
    ],
    "warnings": []
  },
  "diagnosis": {
    "rootCause": "memory-zombie is killed by the kernel for exceeding its memory limit.",
    "category": "oom",
    "confidence": 1.0,
    "reasoning": "…",
    "evidenceRefs": ["last termination reason: OOMKilled", "event OOMKilling x7"],
    "proposedActions": [
      { "type": "set_memory_limit",
        "parameters": { "container": "app", "memory_limit": "256Mi" },
        "reason": "…" }
    ]
  },
  "createdAt": "2026-11-22T08:11:35.298918Z",
  "updatedAt": "2026-11-22T08:11:35.401222Z"
}
```

`evidence` and `diagnosis` are `null` until the agent has produced them. `parameters`
(and every event `payload`) is passed through unchanged, so its keys are snake_case.
`status` is one of `pending`, `investigating`, `awaiting_approval`, `resolved`,
`rejected`, `escalated` (since Phase 3), `failed`. `category` is one of `crash_loop`, `oom`, `bad_release`,
`healthy`, `unknown`.

**`GET /api/v1/incidents/{id}/events`**

```json
[
  { "id": 1, "incidentId": "5f0c…", "type": "node_entered",
    "payload": { "node": "start" }, "createdAt": "2026-11-22T08:11:35.300000Z" }
]
```

`404` for an unknown incident. Event types and payloads are those of the SSE schema.

**`GET /api/v1/health`**

```json
{ "status": "ok", "version": "0.1.0", "dryRun": true,
  "llmProvider": "fake", "watchedNamespaces": ["crypt"] }
```

Never contains a secret.

**Webhook response** becomes `{"created": [ids], "skipped": n, "duplicates": n}`.

### Alertmanager webhook

Accepts the standard Alertmanager `POST` body. Label extraction order:
1. `labels.namespace` (required, and must be in `WATCHED_NAMESPACES`)
2. `labels.deployment` (preferred target); falls back to `labels.service`, then
   `labels.pod`

One `Incident` is created per alert in `alerts[]` with `status == "firing"` that passes
the checks above. Every other alert is skipped and counted: the response is
`{"created": [incident ids], "skipped": n}`.

The fix always targets a Deployment. `collect_evidence` resolves it from the alert
target (`deployment_name_for`): the `app` label of a pod with that name, else the name
with a Deployment pod suffix (`-<hash>-<5 chars>`) removed, else the name unchanged.

### `/decision` endpoint

```
POST /api/v1/incidents/{id}/decision
Body: { "approved": true|false, "reason": "optional string" }

Both paths, in the request:
  0. One conditional UPDATE records the decision and moves the incident from
     "awaiting_approval" to "investigating". If no row matched → 409.
     (A repeated or concurrent decision therefore cannot apply a fix twice.)

Approve path (background task):
  1. Load checkpoint for thread_id=incident_id.
  2. Inject {decision: "approved", decision_reason: reason} into graph state.
  3. Resume graph → routes to apply_fix → summarize.
  4. Incident status → "resolved".

Reject path (background task):
  1. Load checkpoint for thread_id=incident_id.
  2. Inject {decision: "rejected", decision_reason: reason} into graph state.
  3. Resume graph → routes to summarize (skips apply_fix).
  4. Incident status → "rejected".
```

### SSE event schema

```json
{
  "type": "node_entered | analysis_complete | fix_proposed | awaiting_approval | fix_applied | report_written | error",
  "incident_id": "uuid",
  "payload": { ... }
}
```

Events are published via a module-level broadcaster in `app/api/stream.py`. Each
connected `EventSource` client gets its own `asyncio.Queue` via fan-out.

Wire format: every agent event is an unnamed SSE message (`data: <json>`), so the
browser receives all of them in `EventSource.onmessage` and switches on `type`. Only
the initial handshake is a named event (`connected`). Keep-alives are SSE comments.

Ordering: the runner writes the incident row first and publishes the event second.
`awaiting_approval` is published when the graph pauses; `error` when a run fails.

| type               | payload                                                    |
|--------------------|------------------------------------------------------------|
| node_entered       | `{node}` — `start`, then each graph node as it completes   |
| analysis_complete  | `{analysis, confidence}`                                   |
| fix_proposed       | `{proposed_actions: [{name, risk}], risk}`                 |
| awaiting_approval  | `{message, proposed_actions: [{name, risk}]}`              |
| fix_applied        | `{results}`                                                |
| report_written     | `{status, report_length}`                                  |
| error              | `{message}`                                                |

### LLM provider

```
LLMProvider (ABC)
  ├── analyze(prompt: str) -> str                    abstract, free text
  └── diagnose(context: IncidentContext) -> Diagnosis
        default: patterns for category and actions + analyze() for reasoning
                 and confidence ("Confidence: X"; missing or out of range → 0.0)

FakeLLM
  ├── analyze  → "FAKE ANALYSIS: pod crash-wraith is in CrashLoopBackOff ..."
  └── diagnose → the rule-based diagnosis for the evidence (confidence 1.0 for a
                 known pattern, 0.0 for an unknown one)

OpenAIProvider
  └── calls: openai.AsyncOpenAI(api_key, base_url).chat.completions.create(...)
  └── endpoint: OPENAI_BASE_URL; empty means https://api.openai.com/v1;
                https://openrouter.ai/api/v1 for OpenRouter. Always passed explicitly.
  └── model: gpt-4o-mini (default, overridable via OPENAI_MODEL env var;
             with OpenRouter named like openai/gpt-4o-mini)
  └── diagnose: the default above until Phase 3 adds structured output
```

`validate_llm_settings(settings)` runs once at startup and in the provider's
constructor. With `LLM_PROVIDER=openai` it raises `ValueError` when `OPENAI_API_KEY` is
not set, and when the key and the endpoint do not belong together
(`check_key_matches_endpoint`): a key that starts with `sk-or-` only with an endpoint on
`openrouter.ai`, and such an endpoint only with a key of that form. The check needs no
network and builds no client, so a key in the wrong place is never sent anywhere. The
log line of the provider names the model and the host of the endpoint.

The API key is a `SecretStr`: it is masked in `repr()`, logs and serialised settings.
No error message contains any part of it.

### Kubernetes client

```
KubernetesClient(settings)
  reads  (fake data in this phase): list_pods, get_pod_logs, get_events
  writes (stubs in this phase):     restart_deployment, rollback_deployment,
                                    scale_deployment, set_memory_limit
```

Every method runs the namespace guard first (`NamespaceNotWatchedError`). Every write
then raises `DryRunError` when `DRY_RUN=true` and `NotImplementedError` when
`DRY_RUN=false`. `deployment_name_for(target, pods)` resolves the owning Deployment.

The fake cluster is the four demo victims as they look when broken, reported in
whichever watched namespace is asked for:

| Victim          | Pod phase         | Signature                              | Diagnosis     |
|-----------------|-------------------|----------------------------------------|---------------|
| healthy-ghost   | Running           | no warnings                            | `healthy`     |
| memory-zombie   | CrashLoopBackOff  | last termination `OOMKilled`           | `oom`         |
| crash-wraith    | CrashLoopBackOff  | exit code 1, `BackOff` events          | `crash_loop`  |
| cursed-release  | ImagePullBackOff  | failed image pull after a rollout      | `bad_release` |

Any other workload name gets a generic crash loop, so an arbitrary alert target still
follows a defined path.

### Actions registry

```python
ACTIONS: dict[str, ActionDef] = {
    "restart_deployment":  ActionDef(risk="low"),
    "rollback_deployment": ActionDef(risk="medium"),
    "scale_deployment":    ActionDef(risk="low"),
    "set_memory_limit":    ActionDef(risk="medium"),
}
```

`requires_approval` is derived at runtime: `ActionDef.needs_approval(settings)`.

`async execute_action(action_name, params, settings, client=None)` flow:
1. Unknown name → `ActionNotAllowedError`.
2. `params["namespace"]` ∉ `settings.WATCHED_NAMESPACES` → `NamespaceNotWatchedError`.
3. `settings.DRY_RUN` → return
   `{"status": "dry_run", "message": "would <action> <target> in <namespace>"}`.
4. Dispatch to the matching `KubernetesClient` write method (a missing required
   parameter → `InvalidActionParamsError`). In this phase the client raises
   `NotImplementedError`, so no stub can report a fix that was never made.

The Kubernetes write client's own `DryRunError` is a last-resort guard that normal flow
must never trigger. It exists only to catch programming errors where step 3 is bypassed.

Approval helpers in the same module (see "Routing rule"): `should_auto_approve`,
`effective_risk`, `highest_risk`, `may_auto_apply`.

### Tailwind graveyard theme tokens

| Token      | Hex       | Used for                       |
|------------|-----------|--------------------------------|
| tomb-stone | #8B9EA8   | card background, borders       |
| grave-moss | #4A5E45   | accents, low-risk badge        |
| ghost-white| #F0EEF6   | text on dark backgrounds       |
| blood-moon | #C0392B   | high-risk badge, error states  |
| fog        | #BDC3C7   | severity overlay               |
| night-sky  | #0D1117   | page background                |

---

## Data Models

### Incident (SQLModel table)

| Field            | Type              | Notes                                                                 |
|------------------|-------------------|-----------------------------------------------------------------------|
| id               | str (UUID)        | primary key, generated automatically                                  |
| pod_name         | str               | alert target: a Deployment, Service or pod name                       |
| namespace        | str               |                                                                       |
| deployment_name  | str \| None       | owning Deployment, resolved by collect_evidence                       |
| source           | IncidentSource    | alertmanager / manual                                                 |
| fingerprint      | str \| None       | alert fingerprint, for duplicate suppression (T17)                    |
| evidence         | str \| None       | JSON of the Evidence object                                           |
| diagnosis        | str \| None       | JSON of the Diagnosis object                                          |
| status           | IncidentStatus    | pending / investigating / awaiting_approval / resolved / rejected / escalated / failed |
| severity         | Severity          | low / medium / high / critical                                        |
| proposed_action  | str \| None       | names of the proposed actions, comma-separated                        |
| risk             | Risk \| None      | low / medium / high — the highest risk among the proposed actions     |
| confidence       | float \| None     | set by analyze node, range [0, 1]                                     |
| decision         | str \| None       | None / "approved" / "rejected"                                        |
| decision_reason  | str \| None       | human-supplied reason from /decision                                  |
| report           | str \| None       | markdown text written by summarize node                               |
| created_at       | datetime          | auto (UTC)                                                            |
| updated_at       | datetime          | auto (UTC), refreshed on every UPDATE                                 |

SQLite returns timestamps without a zone; the API attaches UTC before serialising.

### IncidentEvent (SQLModel table)

| Field       | Type     | Notes                              |
|-------------|----------|------------------------------------|
| id          | int      | primary key, autoincrement         |
| incident_id | str (FK) | → Incident.id                      |
| type        | str      | node name or event type            |
| payload     | str      | JSON string                        |
| created_at  | datetime | auto                               |

### AgentState (LangGraph state, TypedDict)

| Field            | Set by              | Notes                                                   |
|------------------|---------------------|---------------------------------------------------------|
| incident_id      | runner              | also the checkpoint `thread_id`                         |
| pod_name         | runner              | alert target                                            |
| namespace        | runner              |                                                         |
| started_at       | runner              | ISO time the run started; gives the time to resolution  |
| deployment_name  | collect_evidence    | target of every proposed fix                            |
| evidence         | collect_evidence    | the Evidence object as plain data                       |
| analysis         | analyze             | root cause and reasoning as text                        |
| confidence       | analyze             | float in [0, 1]; missing or out of range → 0.0          |
| diagnosis        | analyze             | the Diagnosis object as plain data; a suggestion only   |
| proposed_actions | propose_fix         | list of `{name, risk, params}`; empty = nothing to fix  |
| decision         | `/decision` only    | `None` / `"approved"` / `"rejected"`; never pre-set     |
| decision_reason  | `/decision` only    |                                                         |
| action_results   | apply_fix           | one result dict per executed action                     |
| report           | summarize           | markdown                                                |
| final_status     | apply_fix, summarize| `"resolved"` / `"rejected"` / `"escalated"`             |

---

## Correctness Properties

A property is something that must hold for every input, not just for the examples a
unit test happens to pick. The first group is checked with Hypothesis property tests;
the rest are invariants enforced in code and covered by example tests. Requirement
numbers below refer to the `R` identifiers in requirements.md (5.6 is R5.6).

### Property 1: Risky fixes always wait for a human

*For any* list of proposed actions in which at least one action has registry risk or
declared risk `medium` or `high`, and *for any* confidence in [0, 1], the router returns
`await_approval`.

**Validates: Requirements 5.6, 6.4**
(`test_any_medium_or_high_risk_forces_human_approval`,
`test_non_auto_risk_always_requires_approval`)

### Property 2: A proposal cannot talk its way past approval

*For any* list of proposals in which an action is unknown, is `medium`/`high` in the
registry, or declares a `medium`/`high`/unrecognised risk, `may_auto_apply` is false —
whatever risk the proposal claims.

**Validates: Requirements 5.5, 5.6**
(`test_risky_or_unknown_proposals_are_never_auto_applied`)

### Property 3: Configuration cannot switch the approval rule off

*For any* list of risk levels given as `AUTO_APPROVE_RISK_LEVELS`, settings either fail
to load or the loaded value contains nothing but `low`.

**Validates: Requirements 2.2**
(`test_loaded_settings_never_auto_approve_medium_or_high`)

### Property 4: A dry run never writes

*For any* allowlisted action and *any* watched namespace, with `DRY_RUN=true`
`execute_action` returns a `dry_run` result and calls no Kubernetes write method.

**Validates: Requirements 5.3, 10.5**
(`test_dry_run_never_calls_the_write_client`)

### Property 5: Unwatched namespaces are refused everywhere

*For any* namespace string not in `WATCHED_NAMESPACES`, every Kubernetes read and every
write raises `NamespaceNotWatchedError` before doing anything else.

**Validates: Requirements 4.3**
(`test_any_unwatched_namespace_refused_reads`,
`test_any_unwatched_namespace_refused_writes`)

### Property 6: A rule-based diagnosis is always safe to hand on

*For any* evidence, the rule-based diagnosis proposes only allowlisted actions, cites
at least one observed signal for every proposal, never carries a target parameter, and
proposes nothing for a healthy or unknown workload.

**Validates: Requirements 11.2, 11.3**
(`test_pattern_diagnosis_is_always_well_formed`)

### Safety invariants (enforced at every layer)

1. `DRY_RUN=true` by default. `execute_action` returns dry-run result; Kubernetes write
   client raises `DryRunError` as backstop.
2. Action name must be in the `ACTIONS` allowlist; unknown names → `ActionNotAllowedError`.
3. Namespace guard runs before any action (read or write) on the k8s client. The
   webhook skips alerts for unwatched namespaces, and the graph's own reads go through
   the client, so an unwatched incident fails at `collect_evidence`.
4. Routing from `propose_fix` to `apply_fix` without `await_approval` only when
   `confidence >= CONFIDENCE_THRESHOLD` AND `risk in AUTO_APPROVE_RISK_LEVELS`.
5. `decision` is never set in initial state; only the `/decision` endpoint sets it.
6. No secret is logged or included in any API response payload.
7. Medium and high risk always need a human. This holds at four layers: the settings
   validator (only `low` may be listed), `should_auto_approve` (hard `low`-only floor),
   the router (`may_auto_apply`), and `apply_fix` (re-checks before executing).
8. An action's risk comes from the registry, never from the proposal that names it.
9. Nothing reports a fix that was not made: with `DRY_RUN=false` the stubs raise, and
   an incident is `resolved` only when `apply_fix` ran or the evidence shows a healthy
   workload, in which case the report says that no action was applied.
10. A decision is accepted once per pause, and only resumes a run that is actually
    paused; it can never start a new investigation or re-apply a fix.
11. A fix is always aimed at the incident's own Deployment and namespace. The
    diagnosis cannot choose the target.

---

## Error Handling

### Terminal status per path

| Path                                              | Final `Incident.status` |
|---------------------------------------------------|-------------------------|
| auto-approve → apply_fix                          | resolved                |
| approved → apply_fix                              | resolved                |
| rejected                                          | rejected                |
| nothing proposed, workload is healthy             | resolved (no action)    |
| nothing proposed, workload not healthy (Phase 3)  | escalated               |
| the diagnosis asks for a human (Phase 3)          | escalated               |
| target is not a Deployment (Phase 3)              | escalated               |
| unhandled exception (incl. `DRY_RUN=false`)       | failed                  |
| incident namespace outside `WATCHED_NAMESPACES`   | failed                  |
| decision recorded but no run is paused            | failed                  |

### Rules

- **Agent runs never raise out of a background task.** `run_agent` and `resume_agent`
  catch every exception, set the incident to `failed`, store a short failure note as
  its report (unless a report already exists), and publish an `error` event. The
  dashboard therefore never shows an incident stuck in `investigating`.
- **`summarize` never invents a success.** It reports `resolved` only when `apply_fix`
  ran or the workload is healthy, `rejected` when a human rejected, and `escalated`
  otherwise, with the reason first in the report ("Why Argus did not act"). It never
  reports `failed`: that status is set by the runner when the run breaks.
- **HTTP errors.** Unknown incident → `404`. Decision on an incident that is not
  `awaiting_approval` → `409`. Invalid body → `422` (FastAPI validation).
- **Webhook input.** Alerts that cannot be acted on are skipped and counted, not
  rejected: Alertmanager retries on non-2xx, and one bad alert must not block the rest
  of the batch.
- **Configuration errors fail at startup.** Invalid settings (unknown LLM provider,
  out-of-range confidence, `medium`/`high` in `AUTO_APPROVE_RISK_LEVELS`,
  `LLM_PROVIDER=openai` without a key, a wildcard in `CORS_ORIGINS`) raise before the
  app serves a request.
- **Schema changes fail at startup, not mid-incident.** There are no migrations. The
  database file records its schema version (`PRAGMA user_version`); a file from another
  version raises `SchemaVersionError`, whose message says to run `make db-reset`.
- **A restart never leaves an incident looking busy.** At startup, incidents still
  `pending` or `investigating` become `failed` with a note; if a fix had been approved,
  the note says it may or may not have been applied. Incidents in `awaiting_approval`
  keep waiting: their run is checkpointed and resumes when a human decides.
- **An alert storm cannot start unlimited runs.** At most `MAX_CONCURRENT_RUNS` runs
  execute at once; the rest wait as `pending`. A failed run releases its slot.
- **A repeated alert is not a new incident** while the first one is still open
  (matched by alert fingerprint).
- **Action errors.** `ActionNotAllowedError`, `NamespaceNotWatchedError`,
  `InvalidActionParamsError`, `ApprovalRequiredError`, `DryRunError` and
  `NotImplementedError` all propagate out of `apply_fix` and fail the run; none is
  swallowed and turned into a result.

---

## Testing Strategy

- **Runner:** `pytest`; async tests use anyio's pytest plugin (`@pytest.mark.anyio`) on
  the asyncio backend. Property tests use Hypothesis.
- **Same-task rule:** each module's unit tests are written in the same task as the
  module. T14 adds one end-to-end test only.
- **Isolation (`tests/conftest.py`, all autouse):** every test runs from an empty
  temporary directory, with Argus environment variables removed and `.env` loading
  disabled. Database tests use `tmp_settings`, a per-test SQLite file that holds both
  the incident table and the LangGraph checkpoints. No test may create or modify
  `argus.db`.
- **No network:** the LLM is `FakeLLM` (or a stubbed OpenAI client); Kubernetes is the
  fake client or a spy subclass that records writes.
- **The approval path must really pause.** The stub `propose_fix` only proposes a
  low-risk restart, which is auto-approved, so tests of pause / approve / reject /
  restart-survival use the `medium_risk_proposal` fixture. A test that never pauses the
  graph does not test approval.
- **Layers:**

| File                    | What it covers                                                        |
|-------------------------|-----------------------------------------------------------------------|
| test_config.py          | defaults, real env vars, `.env.example`, validators, secret masking   |
| test_db.py              | schema, CRUD, `init_db`, `updated_at`, session dependency             |
| test_llm.py             | FakeLLM, provider factory, OpenAI provider with a stubbed client      |
| test_kubernetes.py      | fake reads, namespace guard, write stubs, Deployment name resolution  |
| test_diagnosis.py       | evidence builder, failure patterns, the four victims' diagnoses       |
| test_actions.py         | allowlist, `execute_action` order of checks, dispatch, approval rule  |
| test_agent_graph.py     | routing, nodes, full graph: auto path, pause, approve, reject, restart|
| test_agent_runner.py    | event order, DB-before-event ordering, failure handling               |
| test_stream.py          | broadcaster fan-out, SSE wire format                                  |
| test_hardening.py       | schema version, restart recovery, concurrent-run limit, CORS          |
| test_api.py             | every route, full webhook → decision flows through HTTP               |
| test_e2e.py (T14)       | webhook → resolved, end to end                                        |

- **Frontend:** Vitest with Testing Library on jsdom, next to the code
  (`*.test.ts(x)`). The API client is mocked at the module boundary and `EventSource` is
  replaced by a fake, so no test needs a backend. Covered: the label and icon helpers,
  the API client (request shapes, error mapping, event stream parsing), each component,
  and the live flow in `App.test.tsx` (list before stream, re-fetch on every event,
  approval dialog opens and closes on events, the case file).
- **Definition of done for a task:** `make backend-check` passes (ruff, mypy strict,
  full test suite) for backend work; `make frontend-check` passes (typecheck, tests,
  build) for frontend work.
