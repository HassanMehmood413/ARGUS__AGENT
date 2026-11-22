# Requirements Document

## Introduction

Foundation phase of Argus Agent. Stand up the full project skeleton, connected end to
end, with every layer stubbed but wired together so that a developer can clone the repo,
run `make dev`, open the browser, and see the graveyard dashboard receiving a fake
incident from the agent.

No real Kubernetes calls, no real LLM calls, no real fixes applied.

## Glossary

- **Incident**: one detected problem with a pod, tracked from detection to final report.
- **Agent graph**: the LangGraph state machine that investigates an incident
  (`collect_evidence` → `analyze` → `propose_fix` → `await_approval` / `apply_fix` → `summarize`).
- **Action**: a fix the agent may apply. Only the four allowlisted actions exist:
  `restart_deployment`, `rollback_deployment`, `scale_deployment`, `set_memory_limit`.
- **Risk**: how dangerous an action is: `low`, `medium` or `high`.
- **Confidence**: the LLM's certainty in its analysis, a float in [0, 1].
- **Auto-approve**: applying a fix without a human, allowed only when confidence and
  risk both pass the configured limits.
- **Dry-run**: the default mode (`DRY_RUN=true`) in which no Kubernetes write API is called.
- **Watched namespace**: a namespace listed in `WATCHED_NAMESPACES`; Argus refuses to
  read or act anywhere else.
- **Victim app**: a demo workload that breaks on purpose (for example `ghost-app`).
- **SSE**: Server-Sent Events, the stream that pushes agent events to the dashboard.

## Requirements

### R1 — Repository & tooling scaffold

- R1.1 The repo root is `argus-agent/` and matches the layout in `structure.md` exactly.
- R1.2 A `Makefile` at the root exposes: `make dev`, `make test`, `make lint`,
  `make cluster-up`, `make cluster-down`, `make monitoring-up`.
- R1.3 A `README.md` documents prerequisites and the `make dev` quickstart.
- R1.4 A `.gitignore` covers Python, Node, and kind artefacts. `.kiro/` is never gitignored.
- R1.5 MIT `LICENSE` file is present.

### R2 — Backend skeleton

- R2.1 Backend uses Python 3.11, managed by `uv` with a `pyproject.toml`.
- R2.2 `app/config.py` loads all settings via `pydantic-settings`. Defaults:
  `DRY_RUN=true`, `WATCHED_NAMESPACES=["default"]`, `LLM_PROVIDER=fake`,
  `CONFIDENCE_THRESHOLD=0.8`, `AUTO_APPROVE_RISK_LEVELS=["low"]`.
  `AUTO_APPROVE_RISK_LEVELS` accepts only `["low"]` or `[]`; settings fail to load if it
  contains `medium` or `high`, so the human-approval safety rule cannot be switched off.
- R2.3 `app/main.py` is a FastAPI app factory that mounts the API router and serves a
  health endpoint at `GET /healthz` returning `{"status": "ok"}`.
- R2.4 The API exposes:
  - `GET  /api/v1/incidents` — list incidents, newest first.
  - `GET  /api/v1/incidents/{id}` — get one incident.
  - `POST /api/v1/incidents/{id}/decision` — human decision: `{approved: bool, reason?: string}`.
    Approve → graph resumes to `apply_fix`. Reject → graph resumes to `summarize`,
    final incident status becomes `"rejected"`.
    Only an incident in status `awaiting_approval` accepts a decision; anything else,
    including a repeated decision, returns `409`.
  - `GET  /api/v1/stream` — SSE stream of agent events.
  - `POST /api/v1/webhooks/alertmanager` — receives a standard Alertmanager webhook
    payload. Extracts `namespace` and `deployment` from alert labels (falls back to
    `service`, then `pod`, if `deployment` is absent). Creates an Incident and starts
    the agent. An alert is skipped — no incident, no agent run — when it is not firing,
    has no `namespace` label, names a namespace outside `WATCHED_NAMESPACES`, or names
    no target. Argus never guesses a namespace.
- R2.7 The `Settings` passed to `create_app(settings)` are the only settings used by
  request handlers, the agent runs they start, and the checkpointer. Nothing in the
  request path reads the environment again.
- R2.8 API timestamps are serialised in UTC with an explicit offset.
- R2.5 SQLModel models for `Incident` and `IncidentEvent` are defined in `app/db/models.py`.
  Schema: see Design section.
- R2.6 A `get_session` dependency and `init_db()` function live in `app/db/session.py`.
  Database file defaults to `argus.db`.

### R3 — LLM provider interface

- R3.1 `app/integrations/llm.py` defines an abstract `LLMProvider` with one method:
  `async def analyze(self, prompt: str) -> str`.
- R3.2 `FakeLLM` returns a deterministic canned response without any network call.
- R3.3 `OpenAIProvider` reads `OPENAI_API_KEY` from env and calls the OpenAI chat
  completions API. It must not be instantiated when `LLM_PROVIDER != openai`.
- R3.4 A factory function `get_llm_provider(settings) -> LLMProvider` returns the
  correct implementation based on `settings.LLM_PROVIDER`.

### R4 — Kubernetes integration stub

- R4.1 `app/integrations/kubernetes.py` defines a `KubernetesClient` with async methods:
  `list_pods`, `get_pod_logs`, `get_events`.
- R4.2 In this phase all read methods return hardcoded fake data (a crash-looping pod
  named `ghost-app-xyz`).
- R4.3 The namespace guard applies to both reads and writes: any method called with a
  namespace outside `settings.WATCHED_NAMESPACES` raises `NamespaceNotWatchedError`
  immediately, before any API call or action is attempted.
- R4.4 All Kubernetes write methods (`restart_deployment`, etc.) are present as stubs.
  They check `settings.DRY_RUN` and raise `DryRunError` if true. `DryRunError` is a
  last-resort safety net; normal flow must never reach it because `execute_action`
  handles dry-run before calling the client.
- R4.5 When `settings.DRY_RUN` is false, the write stubs raise `NotImplementedError`
  ("real writes arrive in Phase 4"). A stub never returns a success result for a change
  it did not make. Check order in every write: namespace guard → `DryRunError` →
  `NotImplementedError`.

### R5 — Actions registry

- R5.1 `app/actions/registry.py` defines the allowlist:
  `restart_deployment`, `rollback_deployment`, `scale_deployment`, `set_memory_limit`.
- R5.2 Each action is a dataclass with fields: `name`, `description`, `risk`
  (`low | medium | high`). Whether it requires approval is derived at runtime by
  `needs_approval(settings)`.
- R5.3 `async execute_action(action_name, params, settings, client=None)`:
  1. Checks the allowlist → raises `ActionNotAllowedError` if missing.
  2. Checks that the target namespace is in `settings.WATCHED_NAMESPACES` →
     raises `NamespaceNotWatchedError` if not.
  3. If `settings.DRY_RUN` is true → returns `{"status": "dry_run", "message":
     "would <action_name> <target> in <namespace>"}` without calling the Kubernetes client.
  4. Otherwise dispatches to the matching `KubernetesClient` write method. In this
     phase those methods raise `NotImplementedError` (R4.5), so a live run fails
     loudly; nothing ever returns a success result for a change it did not make.
- R5.4 `DryRunError` exists in `app/integrations/kubernetes.py` as a client-level guard
  only. `execute_action` never raises it; it returns the dry-run result dict instead.
- R5.5 The registry is the single source of truth for risk. `effective_risk(name,
  declared)` returns the registry risk, raised to the declared risk if that is higher;
  a proposal can never lower an action's risk, and an unknown action has no risk.
- R5.6 `may_auto_apply(proposed_actions, confidence, settings)` is the one function
  that decides whether a fix may run without a human. It is true only when the list is
  non-empty and every action is allowlisted, has effective risk `low`, that risk is in
  `AUTO_APPROVE_RISK_LEVELS`, and `confidence >= CONFIDENCE_THRESHOLD`.

### R6 — LangGraph agent skeleton

- R6.1 `app/agents/state.py` defines `AgentState` as a TypedDict with fields:
  `incident_id`, `pod_name`, `namespace`, `deployment_name`, `logs`, `events`,
  `analysis`, `confidence`, `proposed_actions`, `decision`, `decision_reason`,
  `action_results`, `report`, `final_status`.
  - `proposed_actions` is a list of `{name, risk, params}`; one investigation may
    propose several fixes.
  - `deployment_name` is resolved by `collect_evidence` and is the target of every fix.
  - `decision` replaces the old `approved` bool: values are `None | "approved" | "rejected"`.
  - `confidence` is a float in [0, 1] set by the `analyze` node. A missing or
    out-of-range score counts as `0.0`, which always forces human approval.
  - Initial state must never pre-set `decision`; it starts as `None`.
- R6.2 `app/agents/graph.py` wires a LangGraph `StateGraph` with these nodes:
  `collect_evidence` → `analyze` → `propose_fix` → (conditional) → `await_approval`
  or `apply_fix` → `summarize`.
  The `summarize` node is the terminal node on every path (approved, rejected, low-risk).
- R6.3 `await_approval` uses LangGraph's human-in-the-loop interrupt
  (`interrupt_before=["await_approval"]`) so the graph pauses and resumes only when
  `/decision` is called. Resuming with `approved=true` routes to `apply_fix`; resuming
  with `approved=false` routes directly to `summarize` with `decision="rejected"`.
  Resuming means `graph.aupdate_state(config, {decision, decision_reason})` followed by
  a run with `None` as input. A state dict must never be passed as input to a paused
  thread: that starts a new investigation from `collect_evidence` and applies nothing.
- R6.4 Routing from `propose_fix` skips `await_approval` only when `may_auto_apply`
  (R5.6) is true, i.e. ALL of these hold for EVERY action in `state["proposed_actions"]`:
  - `state["confidence"] >= settings.CONFIDENCE_THRESHOLD`
  - the action is allowlisted and its registry risk is in
    `settings.AUTO_APPROVE_RISK_LEVELS`
  If any single proposed action fails either condition, or the list is empty, the graph
  routes to `await_approval`. No other condition may bypass approval.
- R6.5 Node stubs log their name and return fake state updates. `collect_evidence`
  reads through `KubernetesClient`, so the namespace guard applies to the graph's reads.
  `analyze` calls `FakeLLM.analyze()`, which yields `confidence=1.0`.
- R6.7 `apply_fix` re-checks approval itself: it raises `ApprovalRequiredError` unless
  `decision == "approved"` or `may_auto_apply` is true. Routing alone is never the only
  thing between a risky action and execution.
- R6.8 `build_graph(settings, checkpointer)` passes `settings` to every node that
  needs configuration. Nodes do not read the environment.
- R6.9 `summarize` reports `resolved` only when a fix ran, `rejected` when a human
  rejected it, and `failed` otherwise.
- R6.6 Checkpointing uses `langgraph-checkpoint-sqlite` pointed at `argus.db`. A paused
  incident survives a server restart; the `/decision` endpoint reloads the checkpoint
  by `thread_id=incident_id` and resumes the graph.

### R7 — Agent runner & SSE

- R7.1 A background task in `app/api/agent.py` starts one graph run per new incident
  (`run_agent`) and continues a paused run after a decision (`resume_agent`).
- R7.2 Agent events (node entered, analysis result, fix proposed, awaiting approval,
  fix applied, report written, error) are published to an in-process event bus.
- R7.3 `GET /api/v1/stream` streams those events as SSE to the browser using
  `sse-starlette`. Each event is a JSON object: `{type, incident_id, payload}`, sent as
  an unnamed SSE message so a single `EventSource.onmessage` handler receives them all.
- R7.4 The incident row is updated before the matching event is published, so a client
  that re-fetches on every event never reads stale data. `awaiting_approval` is
  published at the moment the graph pauses.
- R7.5 A failed run never raises out of the background task: the incident becomes
  `failed`, a short failure note is stored as its report, and an `error` event is
  published. `resume_agent` refuses (same failure path) when the incident has no run
  paused for approval.
- R7.6 Incident writes made during a run happen off the event loop thread, because the
  incident table and the checkpoints share one SQLite file.

### R8 — Frontend skeleton

- R8.1 Vite + React + TypeScript + Tailwind project in `frontend/`.
- R8.2 Tailwind theme extended with graveyard palette: `tomb-stone` (#8B9EA8),
  `grave-moss` (#4A5E45), `ghost-white` (#F0EEF6), `blood-moon` (#C0392B),
  `fog` (#BDC3C7), `night-sky` (#0D1117).
- R8.3 `GraveyardDashboard` page: renders one `GraveCard` per incident.
- R8.4 `GraveCard` component: shows app name as headstone inscription, pod status as
  an emoji/icon (💀 CrashLoopBackOff, 🧟 OOMKilled, 🪦 Pending, ✅ Running), severity
  fog as a Tailwind opacity class on a fog-colored overlay.
- R8.5 `ArgusEyes` component: plain placeholder (renders two circle divs labelled
  "👁 👁"). No animation or spooky styling in this phase. Appears on the card whose
  pod is currently being investigated.
- R8.6 `ApprovalModal` ("Seal the Ritual"): plain placeholder modal. Shows the proposed
  action, risk badge, and two buttons: "Seal the Ritual ✦" (approve) and "Banish"
  (reject). No spooky styling or animation in this phase. Calls
  `POST /api/v1/incidents/{id}/decision`.
- R8.7 On mount, the frontend first fetches `GET /api/v1/incidents` to populate existing
  incidents, then opens `EventSource /api/v1/stream` for live updates. This order
  ensures incidents created before the browser connected are not missed.
- R8.8 On each SSE event the frontend re-fetches `GET /api/v1/incidents` to sync state.

### R9 — kind cluster setup

- R9.1 `cluster/kind-config.yaml` defines a single-node kind cluster named `argus-local`.
- R9.2 `make cluster-up` runs `kind create cluster --config cluster/kind-config.yaml`.
- R9.3 `make cluster-down` tears down the cluster.
- R9.4 `make monitoring-up` installs `kube-prometheus-stack` via Helm into the
  `monitoring` namespace, using values from `cluster/monitoring/prometheus-values.yaml`.
- R9.5 `cluster/victims/` contains a minimal `ghost-app` Deployment YAML that
  intentionally crash-loops (command: `["sh", "-c", "exit 1"]`).

### R10 — Tests

- R10.1 `pytest` with `anyio` mode for async tests (`@pytest.mark.anyio`, asyncio backend).
- R10.2 Each module's unit tests are written in the same task as the module itself.
  `T14` is a final end-to-end integration test only.
- R10.3 `test_config.py` (written in T02): verifies defaults and env-override for
  `DRY_RUN`, `LLM_PROVIDER`, `CONFIDENCE_THRESHOLD`, and `AUTO_APPROVE_RISK_LEVELS`.
- R10.4 `test_llm.py` (written in T04): verifies `FakeLLM.analyze()` returns a
  non-empty string.
- R10.5 `test_actions.py` (written in T06):
  - `execute_action` with `DRY_RUN=true` returns `{"status": "dry_run", ...}` and
    never raises.
  - `execute_action` with an unknown action name raises `ActionNotAllowedError`.
  - `execute_action` with a namespace outside `WATCHED_NAMESPACES` raises
    `NamespaceNotWatchedError`.
  - Hypothesis property test: for any action list where at least one action has risk
    not in `AUTO_APPROVE_RISK_LEVELS`, the routing function returns `"await_approval"`.
  - Hypothesis property test: with `DRY_RUN=true`, calling `execute_action` on any
    allowlisted action with a watched namespace never calls the Kubernetes write client
    (verified with a spy client).
  - With `DRY_RUN=false`, every action raises `NotImplementedError`.
- R10.6 `test_agent_graph.py` (written in T07/T08): runs the full graph with `FakeLLM`
  and a fake k8s client; asserts every node is visited and the final state contains a
  non-empty `report`. The approval path is tested with a proposal that really pauses the
  graph (a medium-risk action): paused state, approve, reject, and resume after the
  graph and checkpointer are rebuilt.
- R10.7 `test_api.py` (written in T09/T10): uses FastAPI `TestClient`; asserts
  `/healthz`, `/api/v1/incidents`, the `/decision` endpoint (approve and reject paths),
  and the alertmanager webhook return expected shapes, plus the full
  webhook → pause → decision flows. `test_agent_runner.py` and `test_stream.py`
  (written in T10) cover the runner's event order, failure handling and the SSE stream.
- R10.9 Tests never read or write the real `argus.db`: every test runs from a temporary
  working directory, with the developer's environment and `.env` removed.
- R10.8 `T14` end-to-end test: seeds an incident via the alertmanager webhook, runs the
  full graph to completion (low-risk path, so no approval needed), and asserts the
  incident status is `"resolved"` and `report` is non-empty.
