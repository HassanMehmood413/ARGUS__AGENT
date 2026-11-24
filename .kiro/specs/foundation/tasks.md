# Foundation — Tasks

Each task is self-contained. Unit tests for each module are written in the same task
as the module. T14 is a final end-to-end integration test only.

A task is done only when `make backend-check` passes (ruff, mypy, full test suite).

Implementation areas follow `.kiro/steering/roadmap.md`. Kiro implemented T01
through T10. A frontend task is done only when `make frontend-check` passes.

---

- [x] **T01 — Repo scaffold**
  Create the top-level directory structure (`argus-agent/`), `Makefile` (dev, test,
  lint, cluster-up, cluster-down, monitoring-up targets), MIT `LICENSE`, `.gitignore`,
  and `README.md`.
  *Covers: R1*

- [x] **T02 — Backend pyproject & config**
  Create `backend/pyproject.toml` with all dependencies. Create `app/config.py` with
  `Settings`: `DRY_RUN`, `WATCHED_NAMESPACES`, `LLM_PROVIDER`, `DATABASE_URL`,
  `CONFIDENCE_THRESHOLD`, `AUTO_APPROVE_RISK_LEVELS`.
  Write `tests/test_config.py`: verify defaults and env-overrides.
  *Covers: R2.1, R2.2, R10.3*

- [x] **T03 — Database models & session**
  Create `app/db/models.py` (`Incident` with `confidence`, `decision`, `decision_reason`,
  `rejected` status; `IncidentEvent`) and `app/db/session.py` (`get_session`, `init_db`).
  *Covers: R2.5, R2.6*

- [x] **T04 — LLM provider**
  Create `app/integrations/llm.py` with `LLMProvider` ABC, `FakeLLM`, `OpenAIProvider`,
  and `get_llm_provider` factory (raises `ValueError` if openai key missing).
  Write `tests/test_llm.py`: verify `FakeLLM.analyze()` returns non-empty string.
  *Covers: R3, R10.4*

- [x] **T05 — Kubernetes integration stub**
  Create `app/integrations/kubernetes.py` with `KubernetesClient`: read stubs returning
  fake `ghost-app-xyz` data, namespace guard on reads AND writes, `DryRunError` on write
  stubs, `NamespaceNotWatchedError`.
  *Covers: R4*

- [x] **T06 — Actions registry**
  Create `app/actions/registry.py`: `ActionDef`, `ACTIONS` allowlist, async
  `execute_action` (allowlist check → namespace guard → dry-run return → dispatch to the
  `KubernetesClient` write method, which raises `NotImplementedError` in this phase),
  `ActionNotAllowedError`, `NamespaceNotWatchedError` (re-exported), and the approval
  rule: `should_auto_approve`, `effective_risk`, `may_auto_apply`.
  Write `tests/test_actions.py`: dry-run returns dict (never raises), unknown action
  raises `ActionNotAllowedError`, bad namespace raises `NamespaceNotWatchedError`.
  Hypothesis tests: (a) any action whose risk is not in `AUTO_APPROVE_RISK_LEVELS`
  routes to `await_approval`; (b) with `DRY_RUN=true` the k8s write client is never
  called for any allowlisted action in a watched namespace.
  *Covers: R5, R10.5*

- [x] **T07 — Agent state & graph**
  Create `app/agents/state.py` (`AgentState` TypedDict with `confidence`, `decision`,
  `decision_reason`; no `approved` field; `decision` not in initial state).
  Create `app/agents/graph.py`: wire the six-node `StateGraph` with routing from
  `propose_fix` using the `confidence + AUTO_APPROVE_RISK_LEVELS` rule, `await_approval`
  interrupt, approve/reject branches after resume, `summarize` as terminal node,
  `langgraph-checkpoint-sqlite` checkpointer. `build_graph(settings, checkpointer)`
  hands `settings` to the nodes.
  *Covers: R6.1, R6.2, R6.3, R6.4, R6.6, R6.8*

- [x] **T08 — Agent node stubs**
  Implement the six node files under `app/agents/nodes/`:
  `collect_evidence` (reads through the fake `KubernetesClient`, resolves the
  Deployment), `analyze` (calls `FakeLLM`, sets `confidence=1.0`), `propose_fix`,
  `await_approval`, `apply_fix` (re-checks approval, calls `execute_action`, handles
  dry-run result as success, sets status `resolved`), `summarize` (writes report, sets
  final status).
  Write `tests/test_agent_graph.py`: run full graph with `FakeLLM` and fake k8s client
  on the low-risk auto-approve path; assert every node visited and final report
  non-empty. Test the approval path with a medium-risk proposal that really pauses the
  graph: paused state, approve, reject, resume after a rebuild.
  *Covers: R6.5, R6.7, R6.9, R10.6*

- [x] **T09 — FastAPI app & REST routes**
  Create `app/main.py` and `app/api/incidents.py`: `/healthz`, list/get incidents,
  `POST /api/v1/incidents/{id}/decision` (approve → resume to apply_fix; reject →
  resume to summarize with `decision="rejected"`; `409` unless `awaiting_approval`).
  Create `app/api/webhooks.py`: `POST /api/v1/webhooks/alertmanager` (parse payload,
  extract namespace + deployment/service/pod, skip alerts that cannot be acted on,
  create Incident, enqueue agent run).
  Create `app/api/deps.py`: `SessionDep`, `SettingsDep` (settings from `app.state`).
  Write `tests/test_api.py`: healthz, incidents list, decision endpoint (both paths),
  alertmanager webhook return expected shapes, full webhook → decision flows.
  *Covers: R2.3, R2.4, R2.7, R2.8, R10.7*

- [x] **T10 — SSE stream & agent runner**
  Create `app/api/stream.py` (SSE endpoint + per-client queue fan-out broadcaster;
  agent events sent as unnamed SSE messages).
  Create `app/api/agent.py` (background tasks `run_agent` and `resume_agent`: drive the
  graph, write the incident first and publish the typed event second, publish
  `awaiting_approval` when the graph pauses, turn any failure into status `failed` plus
  an `error` event).
  Write `tests/test_agent_runner.py` and `tests/test_stream.py`.
  *Covers: R7, R10.7*

- [x] **T11 — Frontend scaffold** *(owner: implementation)*
  Init Vite + React + TypeScript project in `frontend/`, configure Tailwind with
  graveyard theme tokens as CSS variables. Add `src/api/client.ts` with typed fetch
  wrappers for incidents, incident events, the manual trigger, decision and health, and
  an `EventSource` helper. Types follow the "Incident JSON" in design.md.
  Implement `App.tsx`: fetch incidents on mount first, then open SSE; re-fetch on
  each SSE event. Agent events arrive as unnamed SSE messages: handle them in
  `EventSource.onmessage` and switch on the JSON `type` field.
  Add `typecheck` (`tsc --noEmit`), `test` and `build` npm scripts and a
  `make frontend-check` target that runs all three; `make lint` calls the typecheck.
  *Covers: R8.1, R8.2, R8.7, R8.8, R8.11*

- [x] **T12 — Frontend components** *(owner: implementation)*
  Implement `GraveyardDashboard`, `GraveCard` (status emoji, fog overlay),
  `ArgusEyes` (plain two-circle placeholder, no animation),
  `ApprovalModal` (plain modal, approve/reject buttons calling `/decision`, no
  spooky styling), the incident detail view (evidence, diagnosis, event timeline,
  report) and the "Summon test incident" button with its scenario picker.
  *Covers: R8.3, R8.4, R8.5, R8.6, R8.9, R8.10*

- [x] **T13 — kind cluster & victims** *(owner: implementation)*
  Create `cluster/kind-config.yaml` (single-node, cluster name `argus`).
  Create `cluster/victims/`: namespace `crypt` and the four victim Deployments
  (`healthy-ghost`, `memory-zombie`, `crash-wraith`, `cursed-release`), each labelled
  `argus.dev/victim: "true"` with a container named `app`; the bad second revision of
  `cursed-release` goes in `cluster/victims/broken/`.
  Create `cluster/monitoring/prometheus-values.yaml` (minimal Helm values).
  Create `scripts/seed_incident.py` (POST a fake Alertmanager payload to the local
  backend, for manual testing and the demo).
  Verify the `cluster-up`, `cluster-down`, `monitoring-up`, `victims-up`,
  `victims-status` and `victims-down` Makefile targets on a real kind cluster, and that
  the intended fixes (raise the memory limit, roll back) really heal the victims.
  Needs Docker, `kind` and `helm` installed.
  *Covers: R9*

- [x] **T14 — End-to-end integration test** *(owner: implementation)*
  Write `tests/test_e2e.py`: POST an Alertmanager webhook payload, run the agent graph
  to completion on the low-risk path (no approval needed), assert incident status is
  `"resolved"` and `report` is non-empty. Also covers the approval journey (approve and
  reject), checking that the incident, the stored timeline and the live events agree.
  *Covers: R10.8*

- [x] **T15 — Evidence, diagnosis and fake scenarios** *(owner: implementation)*
  Add the `Evidence` and `Diagnosis` models. `collect_evidence` builds the evidence
  object; `LLMProvider.diagnose()` returns a `Diagnosis`, and `FakeLLM` derives it from
  the evidence with rule-based patterns. `propose_fix` turns the diagnosis into
  proposed actions (allowlist filter, risk from the registry). The fake Kubernetes
  client serves the four victims. Incident gains `deployment_name`, `source`,
  `evidence` and `diagnosis`.
  *Covers: R11.1, R11.2, R11.3, R11.4, R11.13*

- [x] **T16 — Manual trigger and health endpoint** *(owner: implementation)*
  `POST /api/v1/incidents` (scenario, optional namespace; `403` for an unwatched
  namespace) and `GET /api/v1/health`.
  *Covers: R11.5, R11.6*

- [x] **T17 — Duplicate alert suppression** *(owner: implementation)*
  Store the alert fingerprint on the incident; skip a firing alert whose fingerprint
  matches an open incident; report `duplicates` in the webhook response.
  *Covers: R11.7*

- [x] **T18 — Event log** *(owner: implementation)*
  Store every agent event as an `IncidentEvent` before it is broadcast; add
  `GET /api/v1/incidents/{id}/events`.
  *Covers: R11.8*

- [x] **T19 — Operational hardening** *(owner: implementation)*
  Schema-version guard with `make db-reset`; restart recovery for interrupted
  incidents; `MAX_CONCURRENT_RUNS`; `CORS_ORIGINS`.
  *Covers: R11.9, R11.10, R11.11, R11.12*

- [x] **T20 — Continuous integration** *(owner: implementation)*
  `.github/workflows/ci.yml`: `make backend-check` on every push and pull request, and
  the frontend typecheck, tests and build once `frontend/package.json` exists.
  *Covers: R10.10*
