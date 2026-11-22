# Tech stack

- Backend: Python 3.11, FastAPI, LangGraph, Pydantic v2, pydantic-settings,
  official `kubernetes` Python client, httpx, sse-starlette. Package manager: uv.

- Persistence: SQLite via SQLModel for incidents; langgraph-checkpoint-sqlite for pause/resume.

- LLM: behind an `LLMProvider` interface, with an OpenAI implementation and a `FakeLLM`
  for tests and offline demos.

- Frontend: React, TypeScript, Vite, Tailwind CSS.

- Local cluster: kind. Monitoring: kube-prometheus-stack via Helm.

- Tests: pytest, Hypothesis (property-based tests). Async tests use `@pytest.mark.anyio`.

# Safety rules (never break these)

- DRY_RUN defaults to true. In dry-run mode, no code may call a Kubernetes write API.

- Only allowlisted actions may run: restart_deployment, rollback_deployment,
  scale_deployment, set_memory_limit.

- Never delete any Kubernetes resource.

- Never act on namespaces outside WATCHED_NAMESPACES.

- Any action with risk "medium" or "high" must require human approval.

- Secrets come only from environment variables. Never hardcode or log them.

- An action's risk comes from the ACTIONS registry, never from the proposal or the LLM.

- Never report a fix that was not made. A stub raises; it does not return success.

- When DRY_RUN is false or DEMO_MODE is true, every endpoint that can change the
  cluster or approve a change requires ACCESS_CODE, and the app refuses to start
  without one. (Arrives in Phase 4.)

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

- Resume a paused graph with `aupdate_state(...)` then a run whose input is `None`.
  Passing a state dict restarts the investigation instead of resuming it.

- Update the database before publishing the event that announces the change.

- Log messages are ASCII only (a Windows console cannot print arrows).

# Definition of done

A task is finished only when `make backend-check` passes: `ruff check`, `mypy` (strict)
and the full pytest suite. Do not tick a task in tasks.md before that.

- Tests never read or write the real `argus.db`, the developer's environment or `.env`
  (the autouse fixtures in `tests/conftest.py` enforce this; do not bypass them).

- A test must exercise what its name claims. The approval path is only tested when the
  graph really pauses: use the `medium_risk_proposal` fixture.

- When code and spec disagree, fix one of them in the same change. Specs in
  `.kiro/specs/` describe the code as it is.
