# Foundation — Design

## 1. Directory layout

```
argus-agent/
├── .kiro/
│   ├── specs/foundation/        # requirements.md, design.md, tasks.md
│   └── steering/                # product.md, tech.md, structure.md
├── backend/
│   ├── pyproject.toml
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py
│   │   ├── config.py
│   │   ├── api/
│   │   │   ├── __init__.py
│   │   │   ├── incidents.py     # REST routes + /decision endpoint
│   │   │   ├── webhooks.py      # POST /api/v1/webhooks/alertmanager
│   │   │   └── stream.py        # SSE route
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
│   │   │   ├── prometheus.py
│   │   │   └── llm.py
│   │   ├── actions/
│   │   │   ├── __init__.py
│   │   │   └── registry.py
│   │   └── db/
│   │       ├── __init__.py
│   │       ├── models.py
│   │       └── session.py
│   └── tests/
│       ├── conftest.py
│       ├── test_config.py
│       ├── test_llm.py
│       ├── test_actions.py
│       ├── test_agent_graph.py
│       ├── test_api.py
│       └── test_e2e.py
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

## 2. Data models

### Incident (SQLModel table)

| Field            | Type              | Notes                                                                 |
|------------------|-------------------|-----------------------------------------------------------------------|
| id               | str (UUID)        | primary key                                                           |
| pod_name         | str               |                                                                       |
| namespace        | str               |                                                                       |
| status           | IncidentStatus    | pending / investigating / awaiting_approval / resolved / rejected / failed |
| severity         | Severity          | low / medium / high / critical                                        |
| proposed_action  | str \| None       |                                                                       |
| risk             | Risk \| None      | low / medium / high                                                   |
| confidence       | float \| None     | set by analyze node, range [0, 1]                                     |
| decision         | str \| None       | None / "approved" / "rejected"                                        |
| decision_reason  | str \| None       | human-supplied reason from /decision                                  |
| report           | str \| None       | markdown text written by summarize node                               |
| created_at       | datetime          | auto                                                                  |
| updated_at       | datetime          | auto                                                                  |

### IncidentEvent (SQLModel table)

| Field       | Type     | Notes                              |
|-------------|----------|------------------------------------|
| id          | int      | primary key, autoincrement         |
| incident_id | str (FK) | → Incident.id                      |
| type        | str      | node name or event type            |
| payload     | str      | JSON string                        |
| created_at  | datetime | auto                               |

---

## 3. Agent graph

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
auto_approve = (
    state["confidence"] >= settings.CONFIDENCE_THRESHOLD
    and all(
        action["risk"] in settings.AUTO_APPROVE_RISK_LEVELS
        for action in state["proposed_actions"]
    )
)
→ "apply_fix"        if auto_approve
→ "await_approval"   otherwise
```

Auto-approve requires EVERY proposed action to pass the risk check. A single
medium- or high-risk action in the list forces human approval, regardless of
confidence. No other condition may bypass `await_approval`.

### After `await_approval` resumes

The `/decision` endpoint injects `{decision, decision_reason}` into the graph state,
then calls `graph.update_state()` and resumes execution:
- `decision == "approved"` → routes to `apply_fix`
- `decision == "rejected"` → routes directly to `summarize`

### Dry-run behavior in `apply_fix`

`apply_fix` calls `execute_action(...)`. When `DRY_RUN=true`, `execute_action` returns
`{"status": "dry_run", "message": "would restart_deployment ghost-app"}` without
contacting the Kubernetes client. The node treats this as success, sets the incident
status to `"resolved"`, and passes to `summarize`.

### Terminal status per path

| Path                     | Final `Incident.status` |
|--------------------------|-------------------------|
| auto-approve → apply_fix | resolved                |
| approved → apply_fix     | resolved                |
| rejected                 | rejected                |
| unhandled exception      | failed                  |

### Checkpointing

Every node persists state via `langgraph-checkpoint-sqlite` (`argus.db`). The
`thread_id` is `incident_id`. When the server restarts, the `/decision` endpoint
reconstructs the graph, loads the checkpoint by `thread_id`, and resumes from the
interrupted `await_approval` node.

---

## 4. API surface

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
1. `labels.namespace` (required)
2. `labels.deployment` (preferred target); falls back to `labels.service`

One `Incident` is created per alert in `alerts[]` with `status == "firing"`.

### `/decision` endpoint

```
POST /api/v1/incidents/{id}/decision
Body: { "approved": true|false, "reason": "optional string" }

Approve path:
  1. Load checkpoint for thread_id=incident_id.
  2. Inject {decision: "approved", decision_reason: reason} into graph state.
  3. Resume graph → routes to apply_fix → summarize.
  4. Incident status → "resolved".

Reject path:
  1. Load checkpoint for thread_id=incident_id.
  2. Inject {decision: "rejected", decision_reason: reason} into graph state.
  3. Resume graph → routes to summarize (skips apply_fix).
  4. Incident status → "rejected".
```

---

## 5. SSE event schema

```json
{
  "type": "node_entered | analysis_complete | fix_proposed | awaiting_approval | fix_applied | report_written",
  "incident_id": "uuid",
  "payload": { ... }
}
```

Events are published via a module-level broadcaster in `app/api/stream.py`. Each
connected `EventSource` client gets its own `asyncio.Queue` via fan-out.

---

## 6. LLM provider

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

---

## 7. Actions registry

```python
ACTIONS: dict[str, ActionDef] = {
    "restart_deployment":  ActionDef(risk="low"),
    "rollback_deployment": ActionDef(risk="medium"),
    "scale_deployment":    ActionDef(risk="low"),
    "set_memory_limit":    ActionDef(risk="medium"),
}
```

`requires_approval` is derived at runtime: `risk not in settings.AUTO_APPROVE_RISK_LEVELS`.

`execute_action(action_name, params, settings)` flow:
1. Unknown name → `ActionNotAllowedError`.
2. `params["namespace"]` ∉ `settings.WATCHED_NAMESPACES` → `NamespaceNotWatchedError`.
3. `settings.DRY_RUN` → return `{"status": "dry_run", "message": "would <action> <target>"}`.
4. Dispatch to stub implementation.

The Kubernetes write client's own `DryRunError` is a last-resort guard that normal flow
must never trigger. It exists only to catch programming errors where step 3 is bypassed.

---

## 8. Frontend state machine

```
mount
 ├─ fetch GET /api/v1/incidents → populate cards (catches incidents from before connect)
 └─ open EventSource /api/v1/stream
      ├─ node_entered(incident_id)   → set investigating=incident_id (shows ArgusEyes)
      ├─ fix_proposed                → update card with proposed action + risk
      ├─ awaiting_approval           → open ApprovalModal for that incident_id
      ├─ fix_applied                 → re-fetch incidents
      ├─ report_written              → re-fetch incidents, close ApprovalModal
      └─ any event                   → re-fetch incidents
```

`ApprovalModal` calls `POST /api/v1/incidents/{id}/decision` with `{approved, reason}`.

---

## 9. Safety invariants (enforced at every layer)

1. `DRY_RUN=true` by default. `execute_action` returns dry-run result; Kubernetes write
   client raises `DryRunError` as backstop.
2. Action name must be in the `ACTIONS` allowlist; unknown names → `ActionNotAllowedError`.
3. Namespace guard runs before any action (read or write) on the k8s client.
4. Routing from `propose_fix` to `apply_fix` without `await_approval` only when
   `confidence >= CONFIDENCE_THRESHOLD` AND `risk in AUTO_APPROVE_RISK_LEVELS`.
5. `decision` is never set in initial state; only the `/decision` endpoint sets it.
6. No secret is logged or included in any API response payload.

---

## 10. Tailwind graveyard theme tokens

| Token      | Hex       | Used for                       |
|------------|-----------|--------------------------------|
| tomb-stone | #8B9EA8   | card background, borders       |
| grave-moss | #4A5E45   | accents, low-risk badge        |
| ghost-white| #F0EEF6   | text on dark backgrounds       |
| blood-moon | #C0392B   | high-risk badge, error states  |
| fog        | #BDC3C7   | severity overlay               |
| night-sky  | #0D1117   | page background                |
