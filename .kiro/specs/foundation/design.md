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

### Directory layout

```
argus-agent/
├── .kiro/
│   ├── specs/foundation/        # requirements.md, design.md, tasks.md
│   └── steering/                # product.md, tech.md, structure.md
├── backend/
│   ├── pyproject.toml
│   ├── uv.lock                  # tracked: every clone installs the same versions
│   ├── .python-version          # 3.11
│   ├── .env.example
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py
│   │   ├── config.py
│   │   ├── api/
│   │   │   ├── __init__.py
│   │   │   ├── deps.py          # SessionDep, SettingsDep (settings from app.state)
│   │   │   ├── incidents.py     # REST routes + /decision endpoint
│   │   │   ├── webhooks.py      # POST /api/v1/webhooks/alertmanager
│   │   │   ├── stream.py        # SSE route + broadcaster
│   │   │   └── agent.py         # run_agent / resume_agent (background tasks)
│   │   ├── agents/
│   │   │   ├── __init__.py
│   │   │   ├── state.py
│   │   │   ├── graph.py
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
│   │       └── session.py
│   └── tests/
│       ├── conftest.py          # isolation: temp cwd, clean env, temp database
│       ├── test_config.py
│       ├── test_db.py
│       ├── test_llm.py
│       ├── test_kubernetes.py
│       ├── test_actions.py
│       ├── test_agent_graph.py
│       ├── test_api.py
│       ├── test_agent_runner.py
│       ├── test_stream.py
│       └── test_e2e.py          # T14
├── frontend/
│   ├── package.json
│   ├── vite.config.ts
│   ├── tailwind.config.ts
│   ├── tsconfig.json
│   ├── index.html
│   └── src/
│       ├── main.tsx
│       ├── App.tsx
│       ├── api/
│       │   └── client.ts        # fetch wrappers + EventSource
│       ├── components/
│       │   ├── GraveyardDashboard.tsx
│       │   ├── GraveCard.tsx
│       │   ├── ArgusEyes.tsx
│       │   └── ApprovalModal.tsx
│       └── types/
│           └── incident.ts
├── cluster/
│   ├── kind-config.yaml
│   ├── monitoring/
│   │   └── prometheus-values.yaml
│   └── victims/
│       └── ghost-app.yaml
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

→ "apply_fix"        if auto_approve
→ "await_approval"   otherwise
```

Auto-approve requires EVERY proposed action to pass the risk check. A single
medium- or high-risk action in the list forces human approval, regardless of
confidence. No other condition may bypass `await_approval`.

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
`{"status": "dry_run", "message": "would restart_deployment ghost-app in default"}`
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
  └── analyze(prompt: str) -> str

FakeLLM
  └── returns: "FAKE ANALYSIS: pod ghost-app-xyz is in CrashLoopBackOff ..."

OpenAIProvider
  └── calls: openai.AsyncOpenAI().chat.completions.create(...)
  └── model: gpt-4o-mini (default, overridable via OPENAI_MODEL env var)
```

`get_llm_provider(settings)` raises `ValueError` if `LLM_PROVIDER=openai` and
`OPENAI_API_KEY` is not set, so misconfiguration fails fast at startup.

The API key is a `SecretStr`: it is masked in `repr()`, logs and serialised settings.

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
| status           | IncidentStatus    | pending / investigating / awaiting_approval / resolved / rejected / failed |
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
| deployment_name  | collect_evidence    | target of every proposed fix                            |
| logs             | collect_evidence    |                                                         |
| events           | collect_evidence    | list of JSON-friendly dicts                             |
| analysis         | analyze             | free text from the LLM                                  |
| confidence       | analyze             | float in [0, 1]; missing or out of range → 0.0          |
| proposed_actions | propose_fix         | list of `{name, risk, params}`                          |
| decision         | `/decision` only    | `None` / `"approved"` / `"rejected"`; never pre-set     |
| decision_reason  | `/decision` only    |                                                         |
| action_results   | apply_fix           | one result dict per executed action                     |
| report           | summarize           | markdown                                                |
| final_status     | apply_fix, summarize| `"resolved"` / `"rejected"` / `"failed"`                |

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
   an incident is `resolved` only when `apply_fix` ran.
10. A decision is accepted once per pause, and only resumes a run that is actually
    paused; it can never start a new investigation or re-apply a fix.

---

## Error Handling

### Terminal status per path

| Path                                              | Final `Incident.status` |
|---------------------------------------------------|-------------------------|
| auto-approve → apply_fix                          | resolved                |
| approved → apply_fix                              | resolved                |
| rejected                                          | rejected                |
| unhandled exception (incl. `DRY_RUN=false`)       | failed                  |
| incident namespace outside `WATCHED_NAMESPACES`   | failed                  |
| decision recorded but no run is paused            | failed                  |

### Rules

- **Agent runs never raise out of a background task.** `run_agent` and `resume_agent`
  catch every exception, set the incident to `failed`, store a short failure note as
  its report (unless a report already exists), and publish an `error` event. The
  dashboard therefore never shows an incident stuck in `investigating`.
- **`summarize` never invents a success.** It reports `resolved` only when `apply_fix`
  ran, `rejected` when a human rejected, and `failed` otherwise.
- **HTTP errors.** Unknown incident → `404`. Decision on an incident that is not
  `awaiting_approval` → `409`. Invalid body → `422` (FastAPI validation).
- **Webhook input.** Alerts that cannot be acted on are skipped and counted, not
  rejected: Alertmanager retries on non-2xx, and one bad alert must not block the rest
  of the batch.
- **Configuration errors fail at startup.** Invalid settings (unknown LLM provider,
  out-of-range confidence, `medium`/`high` in `AUTO_APPROVE_RISK_LEVELS`,
  `LLM_PROVIDER=openai` without a key) raise before the app serves a request.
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
| test_actions.py         | allowlist, `execute_action` order of checks, dispatch, approval rule  |
| test_agent_graph.py     | routing, nodes, full graph: auto path, pause, approve, reject, restart|
| test_agent_runner.py    | event order, DB-before-event ordering, failure handling               |
| test_stream.py          | broadcaster fan-out, SSE wire format                                  |
| test_api.py             | every route, full webhook → decision flows through HTTP               |
| test_e2e.py (T14)       | webhook → resolved, end to end                                        |

- **Definition of done for a task:** `make backend-check` passes (ruff, mypy strict,
  full test suite).
