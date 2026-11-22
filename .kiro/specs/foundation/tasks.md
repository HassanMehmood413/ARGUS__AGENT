# Foundation — Tasks

Each task is self-contained. Unit tests for each module are written in the same task
as the module. T14 is a final end-to-end integration test only.

---

- [ ] **T01 — Repo scaffold**
  Create the top-level directory structure (`argus-agent/`), `Makefile` (dev, test,
  lint, cluster-up, cluster-down, monitoring-up targets), MIT `LICENSE`, `.gitignore`,
  and `README.md`.
  *Covers: R1*

- [ ] **T02 — Backend pyproject & config**
  Create `backend/pyproject.toml` with all dependencies. Create `app/config.py` with
  `Settings`: `DRY_RUN`, `WATCHED_NAMESPACES`, `LLM_PROVIDER`, `DATABASE_URL`,
  `CONFIDENCE_THRESHOLD`, `AUTO_APPROVE_RISK_LEVELS`.
  Write `tests/test_config.py`: verify defaults and env-overrides.
  *Covers: R2.1, R2.2, R10.3*

- [ ] **T03 — Database models & session**
  Create `app/db/models.py` (`Incident` with `confidence`, `decision`, `decision_reason`,
  `rejected` status; `IncidentEvent`) and `app/db/session.py` (`get_session`, `init_db`).
  *Covers: R2.5, R2.6*

- [ ] **T04 — LLM provider**
  Create `app/integrations/llm.py` with `LLMProvider` ABC, `FakeLLM`, `OpenAIProvider`,
  and `get_llm_provider` factory (raises `ValueError` if openai key missing).
  Write `tests/test_llm.py`: verify `FakeLLM.analyze()` returns non-empty string.
  *Covers: R3, R10.4*

- [ ] **T05 — Kubernetes integration stub**
  Create `app/integrations/kubernetes.py` with `KubernetesClient`: read stubs returning
  fake `ghost-app-xyz` data, namespace guard on reads AND writes, `DryRunError` on write
  stubs, `NamespaceNotWatchedError`.
  *Covers: R4*

- [ ] **T06 — Actions registry**
  Create `app/actions/registry.py`: `ActionDef`, `ACTIONS` allowlist, `execute_action`
  (allowlist check → namespace guard → dry-run return → stub dispatch),
  `ActionNotAllowedError`, `NamespaceNotWatchedError` (re-exported).
  Write `tests/test_actions.py`: dry-run returns dict (never raises), unknown action
  raises `ActionNotAllowedError`, bad namespace raises `NamespaceNotWatchedError`.
  Hypothesis tests: (a) any action whose risk is not in `AUTO_APPROVE_RISK_LEVELS`
  routes to `await_approval`; (b) with `DRY_RUN=true` the k8s write client is never
  called for any allowlisted action in a watched namespace.
  *Covers: R5, R10.5*

- [ ] **T07 — Agent state & graph**
  Create `app/agents/state.py` (`AgentState` TypedDict with `confidence`, `decision`,
  `decision_reason`; no `approved` field; `decision` not in initial state).
  Create `app/agents/graph.py`: wire the six-node `StateGraph` with routing from
  `propose_fix` using the `confidence + AUTO_APPROVE_RISK_LEVELS` rule, `await_approval`
  interrupt, approve/reject branches after resume, `summarize` as terminal node,
  `langgraph-checkpoint-sqlite` checkpointer.
  *Covers: R6.1, R6.2, R6.3, R6.4, R6.6*

- [ ] **T08 — Agent node stubs**
  Implement the six node files under `app/agents/nodes/`:
  `collect_evidence`, `analyze` (calls `FakeLLM`, sets `confidence=1.0`), `propose_fix`,
  `await_approval`, `apply_fix` (calls `execute_action`, handles dry-run result as
  success, sets status `resolved`), `summarize` (writes report, sets final status).
  Write `tests/test_agent_graph.py`: run full graph with `FakeLLM` and fake k8s client
  on the low-risk auto-approve path; assert every node visited and final report non-empty.
  *Covers: R6.5, R10.6*

- [ ] **T09 — FastAPI app & REST routes**
  Create `app/main.py` and `app/api/incidents.py`: `/healthz`, list/get incidents,
  `POST /api/v1/incidents/{id}/decision` (approve → resume to apply_fix; reject →
  resume to summarize with `decision="rejected"`).
  Create `app/api/webhooks.py`: `POST /api/v1/webhooks/alertmanager` (parse payload,
  extract namespace + deployment/service, create Incident, enqueue agent run).
  Write `tests/test_api.py`: healthz, incidents list, decision endpoint (both paths),
  alertmanager webhook return expected shapes.
  *Covers: R2.3, R2.4, R10.7*

- [ ] **T10 — SSE stream & agent runner**
  Create `app/api/stream.py` (SSE endpoint + per-client queue fan-out broadcaster).
  Create `app/api/agent.py` (background task: starts graph run, publishes typed events
  for each node transition).
  *Covers: R7*

- [ ] **T11 — Frontend scaffold**
  Init Vite + React + TypeScript project in `frontend/`, configure Tailwind with
  graveyard theme tokens. Add `src/api/client.ts` with typed fetch wrappers for
  incidents, decision, and `EventSource` helper.
  Implement `App.tsx`: fetch incidents on mount first, then open SSE; re-fetch on
  each SSE event.
  *Covers: R8.1, R8.2, R8.7, R8.8*

- [ ] **T12 — Frontend components**
  Implement `GraveyardDashboard`, `GraveCard` (status emoji, fog overlay),
  `ArgusEyes` (plain two-circle placeholder, no animation),
  `ApprovalModal` (plain modal, approve/reject buttons calling `/decision`, no
  spooky styling).
  *Covers: R8.3, R8.4, R8.5, R8.6*

- [ ] **T13 — kind cluster & victims**
  Create `cluster/kind-config.yaml` (single-node, cluster name `argus-local`).
  Create `cluster/victims/ghost-app.yaml` (crash-loop Deployment).
  Create `cluster/monitoring/prometheus-values.yaml` (minimal Helm values).
  Verify `cluster-up`, `cluster-down`, and `monitoring-up` Makefile targets.
  *Covers: R9*

- [ ] **T14 — End-to-end integration test**
  Write `tests/test_e2e.py`: POST an Alertmanager webhook payload, run the agent graph
  to completion on the low-risk path (no approval needed), assert incident status is
  `"resolved"` and `report` is non-empty.
  *Covers: R10.8*
