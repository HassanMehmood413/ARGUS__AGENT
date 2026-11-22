# Requirements Document

## Introduction

Foundation phase of Argus Agent. Stand up the full project skeleton, connected end to
end, with every layer stubbed but wired together so that a developer can clone the repo,
run `make dev`, open the browser, and see the graveyard dashboard receiving a fake
incident from the agent.

No real Kubernetes calls, no real LLM calls, no real fixes applied.

**Changed by Phase 2.** These requirements describe the Foundation phase as it was
built. Phase 2 (`.kiro/specs/phase-2-monitoring/`) changed the points below; for them
the Phase 2 requirements describe the code as it is today.

- R4.1, R4.2: `KubernetesClient` is an interface; the built-in data lives in
  `FakeKubernetesClient` and has the shape a real cluster reports (a crash-looping pod
  has phase `Running` and status `CrashLoopBackOff`).
- R8.4: the pod icon is chosen from the pod status, not the phase.
- R11.1: the evidence also carries the pod status, container and exit code, the
  Deployment with its revisions, metrics and the log source; the log tail is 200 lines
  with secrets redacted.
- R11.6: the health response also contains `kubernetesMode`.
- R11.7: an alert is also a duplicate while an incident for the same Deployment is
  open, and an alert is identified by its fingerprint together with its start time.
- R2.4: the webhook requires `WEBHOOK_TOKEN` as a bearer token when one is set, and
  skips a target that cannot be a Kubernetes object name.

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
  `make backend-check`, `make frontend-check`, `make db-reset`, `make cluster-up`,
  `make cluster-down`, `make monitoring-up`, `make victims-up`, `make victims-status`,
  `make victims-down`.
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

- R3.1 `app/integrations/llm.py` defines an abstract `LLMProvider` with one abstract
  method, `async def analyze(self, prompt: str) -> str`, and a structured one built on
  it, `async def diagnose(self, context) -> Diagnosis` (R11.2).
- R3.2 `FakeLLM` returns a deterministic canned response without any network call.
- R3.3 `OpenAIProvider` reads `OPENAI_API_KEY` from env and calls the OpenAI chat
  completions API. It must not be instantiated when `LLM_PROVIDER != openai`.
- R3.4 A factory function `get_llm_provider(settings) -> LLMProvider` returns the
  correct implementation based on `settings.LLM_PROVIDER`.
- R3.5 `OpenAIProvider` sends its requests, and with them the key, to the endpoint in
  `OPENAI_BASE_URL`. Empty (the default) means OpenAI's own API; any other value must
  start with `https://`. This makes an OpenAI-compatible service such as OpenRouter
  usable (`https://openrouter.ai/api/v1`, model named like `openai/gpt-4o-mini`). The
  address is always passed to the client explicitly, so an environment variable read
  by the SDK cannot redirect the key.
- R3.6 A key is only ever sent to the provider that issued it. A key of the OpenRouter
  form (it starts with `sk-or-`) is accepted only for an endpoint on `openrouter.ai`,
  and such an endpoint only with a key of that form. With `LLM_PROVIDER=openai`, a
  missing key or a key and endpoint that do not belong together stop the application
  at startup, before any request is made. The error names the two settings and never
  shows any part of the key.

### R4 — Kubernetes integration stub

- R4.1 `app/integrations/kubernetes.py` defines a `KubernetesClient` with async methods:
  `list_pods`, `get_pod_logs`, `get_events`.
- R4.2 In this phase all read methods return hardcoded fake data: the four demo victims
  of R9.5, each showing its own failure (R11.4), and a generic crash loop for any
  workload the fake cluster does not know.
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
  `incident_id`, `pod_name`, `namespace`, `started_at`, `deployment_name`, `evidence`,
  `analysis`, `confidence`, `diagnosis`, `proposed_actions`, `decision`,
  `decision_reason`, `action_results`, `report`, `final_status`.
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
  If any single proposed action fails either condition, the graph routes to
  `await_approval`. No other condition may bypass approval. When nothing is proposed
  there is nothing to apply or approve, and the graph goes straight to `summarize`.
- R6.5 Node stubs log their name and return fake state updates. `collect_evidence`
  reads through `KubernetesClient`, so the namespace guard applies to the graph's reads.
  `analyze` calls `FakeLLM.diagnose()`, which yields `confidence=1.0` for every known
  failure pattern.
- R6.7 `apply_fix` re-checks approval itself: it raises `ApprovalRequiredError` unless
  `decision == "approved"` or `may_auto_apply` is true. Routing alone is never the only
  thing between a risky action and execution.
- R6.8 `build_graph(settings, checkpointer)` passes `settings` to every node that
  needs configuration. Nodes do not read the environment.
- R6.9 `summarize` reports `resolved` when a fix ran or when the evidence shows a
  healthy workload that needed no fix, `rejected` when a human rejected the fix, and
  `failed` otherwise. The report states the root cause, the evidence it rests on, the
  proposed fix with its risk and reason, what was done, who decided, and the time to
  resolution.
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
  `fog` (#BDC3C7), `night-sky` (#0D1117). The tokens are CSS variables declared with
  Tailwind's `@theme` in `src/index.css`, so Phase 5 can restyle the dashboard without
  touching the data flow.
- R8.12 The dashboard calls the API on its own origin (`/api/...`). In development the
  Vite dev server proxies `/api` to the backend (`ARGUS_BACKEND_URL`, default
  `http://localhost:8000`), so Server-Sent Events and REST calls need no CORS setup.
- R8.13 Accessibility baseline, already in the plain version: every status icon is
  paired with a text label, no state is shown by colour alone, the approval dialog
  takes keyboard focus and closes on Escape, and each button says what it does in plain
  words ("Approve: apply this fix", "Reject: change nothing").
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
  ensures incidents created before the browser connected are not missed. Agent events
  are unnamed SSE messages: they are handled in `EventSource.onmessage` and told apart
  by the JSON `type` field.
- R8.8 On each SSE event the frontend re-fetches `GET /api/v1/incidents` to sync state.
- R8.9 Incident detail view: opened from a card. Shows status, severity, target
  deployment, the evidence (pod state, log tail, events), the diagnosis (root cause,
  category, confidence, proposed actions with risk), the event timeline from
  `GET /api/v1/incidents/{id}/events`, and the report. Plain styling in this phase.
- R8.10 "Summon test incident": a button with a scenario picker (`crash_loop`, `oom`,
  `bad_release`) that calls `POST /api/v1/incidents`. It is the way to see the whole
  flow without a cluster: `crash_loop` resolves by itself; `oom` and `bad_release` stop
  for approval.
- R8.11 `npm run typecheck`, `npm test` and `npm run build` exist, and
  `make frontend-check` runs all three. `make lint` calls the typecheck.

### R9 — kind cluster setup

- R9.1 `cluster/kind-config.yaml` defines a single-node kind cluster named `argus`.
- R9.2 `make cluster-up` runs `kind create cluster --config cluster/kind-config.yaml`.
- R9.3 `make cluster-down` tears down the cluster.
- R9.4 `make monitoring-up` installs `kube-prometheus-stack` via Helm into the
  `monitoring` namespace, using values from `cluster/monitoring/prometheus-values.yaml`.
  The chart version is pinned in the Makefile. Grafana and the control-plane scrape
  targets that cannot work in kind are switched off.
- R9.5 `cluster/victims/` contains the namespace `crypt` (`00-namespace.yaml`, so it is
  applied first) and four Deployments, each labelled `argus.dev/victim: "true"`, each
  with a container named `app`, each running as a non-root user with a read-only root
  filesystem:
  - `healthy-ghost` — runs normally (the control).
  - `memory-zombie` — needs about 100 MiB but is limited to 64 MiB, so it is OOMKilled
    on every start. With a limit of 256Mi it starts and stays up.
  - `crash-wraith` — exits with code 1 on start (crash loop caused by its own code).
  - `cursed-release` — a healthy first revision, then a second revision
    (`cluster/victims/broken/`) whose image does not exist, so a rollback fixes it.
- R9.6 `make victims-up` applies `cluster/victims/`, waits until `healthy-ghost` and
  revision 1 of `cursed-release` are running, then applies `cluster/victims/broken/`.
  Afterwards `healthy-ghost` runs and the other three are broken on purpose.
  `make victims-status` shows them. `make victims-down` removes the victims by deleting
  the `crypt` namespace. (A developer command run by a human; the agent's own rule
  against deleting resources is unaffected.)
- R9.7 To watch the victims, the backend is run with `WATCHED_NAMESPACES=crypt`. The
  default stays `default`.
- R9.8 Every `kubectl` and `helm` command in the Makefile names the context
  `kind-argus`. No make target can change another cluster in the user's kubeconfig.
- R9.9 `scripts/seed_incident.py` posts one Alertmanager-shaped alert to a running
  backend, using only the Python standard library.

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
- R10.10 CI (GitHub Actions) runs `make backend-check` on every push and pull request,
  and the frontend typecheck, tests and build once `frontend/package.json` exists.

### R11 — Phase 1 follow-ups (tasks T15–T19)

These complete the fake end-to-end flow and define the API the frontend is built on.

- R11.1 **Evidence.** `collect_evidence` builds one evidence object per incident: the
  target pod (name, namespace, phase, restart count, image, node, last termination
  reason), the log tail, the events, and a list of warnings. It is stored on the
  incident and returned by the API as `evidence`.
- R11.2 **Diagnosis.** `LLMProvider.diagnose(context)` returns a `Diagnosis`:
  `root_cause`, `category`, `confidence` (0–1), `reasoning`, `evidence_refs` (the
  observed signals the conclusion rests on) and `proposed_actions` (`type`,
  `parameters`, `reason`). `FakeLLM` derives it from the evidence with rule-based
  patterns and no network call. A provider that only returns free text gets its
  category and actions from the same patterns, and its confidence from the reply (a
  reply without a usable score counts as 0, which forces approval). The diagnosis is
  stored on the incident and returned by the API as `diagnosis`.
- R11.3 `propose_fix` turns the diagnosis into proposed actions and trusts none of it:
  action types that are not in the allowlist are dropped, each action's risk is copied
  from the registry, and the target is always the incident's own Deployment and
  namespace, whatever the diagnosis says. A diagnosis that proposes nothing (a healthy
  or unknown workload) leads to no fix.
- R11.4 **Fake cluster.** The fake Kubernetes client serves the four victims of R9.5 in
  whichever watched namespace is asked for. Scenarios:

  | Scenario      | Target          | Evidence shows                | Proposed action       | Risk   | Path           |
  |---------------|-----------------|-------------------------------|-----------------------|--------|----------------|
  | `crash_loop`  | crash-wraith    | CrashLoopBackOff, exit code 1 | `restart_deployment`  | low    | automatic      |
  | `oom`         | memory-zombie   | last termination OOMKilled    | `set_memory_limit`    | medium | needs approval |
  | `bad_release` | cursed-release  | new revision cannot start     | `rollback_deployment` | medium | needs approval |

  (In Phase 3 a crash loop caused by the app's own code is escalated instead of
  restarted; this phase has no `escalated` status yet.)
- R11.5 `POST /api/v1/incidents` — manual trigger. Body
  `{scenario?: "crash_loop" | "oom" | "bad_release", namespace?: string}`; scenario
  defaults to `crash_loop`, namespace to the first watched namespace. Creates an
  incident for the scenario's target, starts the agent, and returns `201` with the
  incident. A namespace outside `WATCHED_NAMESPACES` returns `403`; an unknown scenario
  returns `422`.
- R11.6 `GET /api/v1/health` returns
  `{status, version, dryRun, llmProvider, watchedNamespaces}`. `GET /healthz` is
  unchanged.
- R11.7 **Duplicate alerts.** Each webhook incident stores the alert's fingerprint
  (Alertmanager's `fingerprint` field, or a hash of the labels when it is absent). A
  firing alert whose fingerprint matches an incident that is still `pending`,
  `investigating` or `awaiting_approval` creates nothing. The webhook response is
  `{created, skipped, duplicates}`.
- R11.8 **Event log.** Every agent event is stored as an `IncidentEvent` before it is
  broadcast. `GET /api/v1/incidents/{id}/events` returns them oldest first as
  `{id, incidentId, type, payload, createdAt}`.
- R11.9 **Schema version.** `argus.db` records the schema version it was created with.
  If the file was created by a different version, startup fails with a message that
  says to run `make db-reset`. The schema is never altered silently.
- R11.10 **Restart recovery.** At startup, incidents left `pending` or `investigating`
  by a previous process become `failed` with a note explaining why. Incidents in
  `awaiting_approval` are untouched; their run is still checkpointed.
- R11.11 `MAX_CONCURRENT_RUNS` (default 4) limits how many agent runs execute at once.
  Further incidents stay `pending` until a slot is free.
- R11.12 `CORS_ORIGINS` (default: the Vite dev server on localhost and 127.0.0.1, port
  5173) lists the browser origins allowed to call the API.
- R11.13 The incident returned by the API also carries `deploymentName` and `source`
  (`alertmanager` or `manual`).
