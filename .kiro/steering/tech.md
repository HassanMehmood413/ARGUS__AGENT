# Tech stack

- Backend: Python 3.11, FastAPI, LangGraph, Pydantic v2, pydantic-settings,
  official `kubernetes` Python client, httpx, sse-starlette. Package manager: uv.

- Persistence: SQLite via SQLModel for incidents; langgraph-checkpoint-sqlite for pause/resume.

- LLM: behind an `LLMProvider` interface, with an OpenAI implementation and a `FakeLLM`
  for tests and offline demos.

- Frontend: React, TypeScript, Vite, Tailwind CSS.

- Local cluster: kind. Monitoring: kube-prometheus-stack via Helm.

- Tests: pytest, Hypothesis (property-based tests).

# Safety rules (never break these)

- DRY_RUN defaults to true. In dry-run mode, no code may call a Kubernetes write API.

- Only allowlisted actions may run: restart_deployment, rollback_deployment,
  scale_deployment, set_memory_limit.

- Never delete any Kubernetes resource.

- Never act on namespaces outside WATCHED_NAMESPACES.

- Any action with risk "medium" or "high" must require human approval.

- Secrets come only from environment variables. Never hardcode or log them.

# Code rules

Type hints everywhere, small functions, async I/O, structured logging,
tests for every module.
