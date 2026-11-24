---
inclusion: always
---

# Tech stack

- Backend: Python 3.11, FastAPI, LangGraph, Pydantic v2, pydantic-settings,
  official `kubernetes` Python client, httpx, sse-starlette. Package manager: uv.

- Cluster data: behind a `KubernetesClient` and a `MetricsClient` interface, each with a
  fake and a real implementation, chosen together by `KUBERNETES_MODE` (default `fake`).

- Persistence: SQLite via SQLModel for incidents; langgraph-checkpoint-sqlite for pause/resume.

- LLM: behind an `LLMProvider` interface, with an OpenAI implementation and a `FakeLLM`
  for tests and offline demos.

- Frontend: React, TypeScript, Vite, Tailwind CSS.

- Local cluster: kind. Monitoring: kube-prometheus-stack via Helm.

- Deployment: one container image (`Dockerfile`). The backend serves the API and the
  built dashboard (`STATIC_DIR`) on port 8000, as a non-root user (uid 10001), with
  SQLite on the volume `/data`. The image holds no settings and no secrets: they come
  from the environment when it starts, and `.dockerignore` lets only the listed
  source files into the build.

- Tests: pytest, Hypothesis (property-based tests). Async tests use `@pytest.mark.anyio`.

# Safety rules (never break these)

- DRY_RUN defaults to true. In dry-run mode, no code may call a Kubernetes write API.

- Only allowlisted actions may run: restart_deployment, rollback_deployment,
  scale_deployment, set_memory_limit.

- Never delete any Kubernetes resource.

- Never act on namespaces outside WATCHED_NAMESPACES.

- Any action with risk "medium" or "high" must require human approval.

- Secrets come only from environment variables. Never hardcode or log them. CI scans
  every commit with gitleaks (`.gitleaks.toml`). A test that needs something shaped
  like a secret puts a made-up value in `tests/test_redaction.py`, the one exempt file,
  and keeps it shorter than a real key.

- An action's risk comes from the ACTIONS registry, never from the proposal or the LLM.

- Never report a fix that was not made. A stub raises; it does not return success.

- Text that comes out of a cluster (logs, event and container messages) is untrusted
  and may contain secrets. Pass it through `redact_secrets` before it is stored, shown
  or sent anywhere, and redact before truncating.

- Names taken from alert labels are untrusted. Check them with `is_valid_object_name`
  before they go into a Kubernetes selector or a Prometheus query.

- With `KUBERNETES_MODE=real` the cluster Argus talks to is the one named by
  `KUBERNETES_CONTEXT` (or the in-cluster account). Never rely on the kubeconfig's
  current context in scripts, make targets or documentation.

- When DRY_RUN is false or DEMO_MODE is true, every endpoint that can change the
  cluster or approve a change requires ACCESS_CODE, and the app refuses to start
  without one. (Arrives in Phase 4.)

- A decision made in Telegram is accepted only from a Telegram approver (a user in
  TELEGRAM_APPROVER_IDS, or, when that list is empty, the owner of the private chat
  TELEGRAM_CHAT_ID), only in that chat, and only through the same claim as
  `POST /decision`. Telegram vouches for who pressed; the access code guards the HTTP
  API. Never take a decision from a message's text, another chat or anyone else.

- Every diagnosis passes `apply_guardrails` (`app/agents/guardrails.py`), whoever
  produced it: the LLM, the rules or the fallback. The guardrails only remove or lower.
  No crash loop is ever restarted, nor a pod that is running and ready; an app-caused
  crash loop gets no fix at all. One fix at most doubles a memory limit or a replica
  count.

- A fallback diagnosis (the LLM gave no usable answer) is never applied without a
  human, whatever CONFIDENCE_THRESHOLD is. The severity of an incident never changes
  how a fix is approved.

- A fix is applied only to the Deployment as it was diagnosed. An approval can come
  hours later; when the Deployment's revision is no longer the one in the evidence
  (somebody deployed, restarted or rolled it back in between), the fix is refused and
  nothing is written. Without this, a late rollback "to the previous revision" would
  return to the broken release that a person had just replaced.

- The LLM key goes to the endpoint in OPENAI_BASE_URL and nowhere else; a key and an
  endpoint that do not belong together stop the application. A provider's error text
  is never logged, stored or returned (kind and HTTP status only): it can quote the key.

- Text from the cluster reaches an LLM only inside the fences of `app/agents/prompt.py`,
  and the finished prompt is redacted once more. No setting reaches a prompt.

# Demo chaos tools (Phase 5)

The "Summon chaos" buttons break a victim app on purpose so the demo has something to
fix. They write to the cluster, so they are fenced off from everything above:

- Chaos is a demo tool, never an agent action. It is not in the ACTIONS registry, the
  LLM cannot propose it, and the agent graph cannot reach it.
- It exists only when DEMO_MODE=true (default false) and always requires ACCESS_CODE.
- It may only patch Deployments that carry the label `argus.dev/victim: "true"` and
  live in a watched namespace. It uses its own client class and its own RBAC Role.
- It never deletes anything, and it is rate limited.
- DRY_RUN governs the agent's fixes. Chaos does not depend on it, which is why the
  rules above are stricter than the rules for fixes.

# Code rules

Type hints everywhere, small functions, async I/O, structured logging,
tests for every module.

- One `Settings` object per run. It is passed in (`create_app(settings)`,
  `build_graph(settings, ...)`, `run_agent(..., settings)`); code below the entry
  points never calls `get_settings()` or reads the environment.

- The incident table and the LangGraph checkpoints share one SQLite file. Inside an
  agent run, write incidents with `asyncio.to_thread`, never directly on the event loop.

- Run one Argus process and one replica with that SQLite volume. Watcher and webhook
  detections share a process lock around checking coverage and creating incidents.
  Multiple workers require a different persistence and coordination design.

- Resume a paused graph with `aupdate_state(...)` then a run whose input is `None`.
  Passing a state dict restarts the investigation instead of resuming it.

- Update the database before publishing the event that announces the change.

- A request's database session closes when its route function returns (`SessionDep`
  has scope "function"). Work that outlives the request, such as the investigation
  a webhook starts, opens its own short sessions. With FastAPI's default scope the
  session stayed open until the background task ended, and twenty alerts at once
  used up the connection pool.

- Cluster access goes through `app.integrations.clients`. The clients are built once at
  startup and passed in next to `Settings` (`run_agent(..., clients)`,
  `build_graph(settings, checkpointer, clients)`); a node or a route never builds one.

- The namespace guard lives in the client base classes (`KubernetesClient`,
  `MetricsClient`): public read methods are final and call the `_`-prefixed method an
  implementation provides. A new implementation overrides only those.

- The fake cluster data keeps the shape a real cluster reports (it was checked against
  kind): a crash-looping pod has phase `Running`, one that cannot pull its image is
  `Pending`. Code reads the pod **status**, never the phase, to decide what is wrong.

- A cluster read that fails becomes a warning in the evidence, not a failed incident,
  unless nothing can be investigated without it (the pod list). Prometheus is never
  required.

- Validate untrusted strings with `re.fullmatch`. A pattern that ends in `$` accepts a
  trailing newline.

- Log messages are ASCII only (a Windows console cannot print arrows).

- Prompt templates are versioned files (`app/prompts/<name>.v<N>.md`). A change of
  wording is a new file, never an edit: an incident names the version it was asked
  with. After a change, record the LLM answers again (`scripts/record_llm_fixtures.py`).

- Tests never use the network (a guard in `tests/conftest.py`). LLM answers are
  replayed from `tests/fixtures/llm/`; the real API is called only by hand.

- Redaction rules find their secrets in the original text, all at once, and none
  matches across a line break. A rule applied to another rule's output can lose the
  context it needs (Hypothesis found two such leaks).

# Definition of done

A task is finished only when `make backend-check` passes: `ruff check`, `mypy` (strict)
and the full pytest suite. Do not tick a task in tasks.md before that.

- Tests never read or write the real `argus.db`, the developer's environment or `.env`
  (the autouse fixtures in `tests/conftest.py` enforce this; do not bypass them).

- A test must exercise what its name claims. The approval path is only tested when the
  graph really pauses: use the `medium_risk_proposal` fixture.

- When code and spec disagree, fix one of them in the same change. Specs in
  `.kiro/specs/` describe the code as it is.

- No test opens a network connection or needs a cluster. The real Kubernetes client is
  tested against the recorded cluster in `tests/kube_fixtures.py`, Prometheus against
  `httpx.MockTransport`.

- State a property so that it cannot fail by coincidence. "The secret is not in the
  output" fails when a generated secret happens to occur in text that is kept on
  purpose; "the output is the same for any two secrets" does not.
