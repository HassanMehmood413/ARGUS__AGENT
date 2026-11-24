# Implementation Plan: Phase 3 — AI Analyzer

## Overview

A task is done only when `make backend-check` passes (ruff, mypy strict, full pytest
suite) for backend tasks, and `make frontend-check` for the plain UI parts.

Task IDs and owners follow `.kiro/steering/roadmap.md`. `LLM_PROVIDER=fake` stays the
default, so the suite and CI need no API key and make no network call. `DRY_RUN` stays
true throughout Phase 3: every fix in this phase is a dry run.

The API key (an OpenRouter key for now) is used only for the manual steps of tasks 7
and 8. It is read from `backend/.env` by the process that needs it and is never
printed, logged, echoed, or written to a file, a test, a fixture or a commit. Until
task 2 is built the key must not be used at all: the code before it has no
`OPENAI_BASE_URL` and would send any key to OpenAI's own API.

## Task Dependency Graph

```json
{
  "waves": [
    {
      "id": 1,
      "tasks": ["1", "4"],
      "note": "The pattern rules and the prompt do not depend on each other"
    },
    {
      "id": 2,
      "tasks": ["2", "3"],
      "note": "The provider needs the prompt and the response model; the guardrails need the rules' helpers"
    },
    {
      "id": 3,
      "tasks": ["5", "6", "8"],
      "note": "Retry, budget and fallback wrap the provider; escalation needs the guardrails; frozen-specter needs the hung-process rule"
    },
    {
      "id": 4,
      "tasks": ["7"],
      "note": "Recorded fixtures, the offline guard and the check on the real cluster come last"
    }
  ]
}
```

## Tasks

- [x] 1. **P3-T01 — Pattern pre-analysis** *(owner: implementation)*

  Extend `app/agents/patterns.py`:
  - `is_app_caused_crash_loop(evidence)`: crash loop, termination reason `Error`, exit
    code not 0, no OOM and no image-pull signal.
  - New categories `not_responding` (running, not ready, not in a crash loop, readiness probe
    failures) and `cpu_saturation` (CPU usage at 90% of a known CPU limit).
  - A crash loop proposes no action any more and asks for escalation; a hung process
    proposes `restart_deployment`; CPU saturation proposes one more replica.
  - `suggest_memory_limit` returns `min(2 x current, MAX_MEMORY_LIMIT)` and nothing when
    the current limit is unknown or already at the maximum (the 256Mi floor goes).
  - The result is usable as a hint for the LLM and as the fallback diagnosis.

  Add the settings `MAX_MEMORY_LIMIT`, `MIN_REPLICAS`, `MAX_REPLICAS`. Update the
  comment in `cluster/victims/memory-zombie.yaml` (the fix is 128Mi).

  Tests: `tests/test_patterns.py`; the Phase 1 and 2 tests that expect a restart for a
  crash loop or 256Mi are changed to the new rules.

  *Covers: R1, R9.4, R9.5*

- [x] 2. **P3-T02 — OpenAI provider with structured output** *(owner: implementation)*

  - `LLMDiagnosis` and `LLMAction` in `app/agents/diagnosis.py`: explicit parameters, no
    risk and no target field, extra fields forbidden. `Diagnosis` gains `escalate`,
    `escalation_reason`, `source`, `model`, `prompt_version`, `guardrail_notes`.
  - `OpenAIProvider.diagnose(context, hint)` with the SDK's structured-output call,
    temperature 0, validated answer converted to a `Diagnosis` with `source="llm"`.
    Refusal, cut-off and invalid answers raise `LLMUnavailableError`.
  - `LLMProvider.diagnose(context, hint)` for all providers; `FakeLLM` returns the hint.
    The free-text `analyze` method is removed.
  - `Clients.llm`: the provider is built once at startup and passed to the runs;
    `analyze` takes it from the clients. A missing key stops the application.
  - `OPENAI_BASE_URL`: empty for OpenAI's own API, `https://openrouter.ai/api/v1` for
    OpenRouter. The key goes to that endpoint only. A key and an endpoint that do not
    belong together (an OpenRouter key without OpenRouter's URL, or the reverse) stop
    the application before any request is made. No header names the project.
  - Provider errors are kept as class and HTTP status only.

  Tests: `tests/test_llm.py` (real SDK on a mock transport; the request goes to the
  configured endpoint and nowhere else), `tests/test_clients.py`, `tests/test_config.py`.

  *Covers: R2, R9.6*

- [x] 3. **P3-T03 — Guardrails** *(owner: implementation)*

  Create `app/agents/guardrails.py` with `apply_guardrails(diagnosis, context, settings)`:
  allowlist; memory step limit and `MAX_MEMORY_LIMIT`; no memory fix without a current
  limit; container must exist; replica step and bounds; rollback only with an earlier
  revision; no restart for a crash loop of any kind; escalate flag drops all actions;
  confidence rules; every drop and change recorded in `guardrail_notes`. Call it in
  `analyze` for every diagnosis, whatever its source.

  Tests: `tests/test_guardrails.py`. Properties: for any LLM output the proposed actions
  are allowlisted, bounded, aimed at the incident's Deployment and carry the registry's
  risk; no crash loop is ever restarted, and an app-caused one is always escalated; the
  severity of an incident never changes the route; no memory fix without a current
  limit; escalation drops every action.

  *Covers: R3*

- [x] 4. **P3-T04 — Prompt safety** *(owner: implementation)*

  - `app/prompts/diagnosis.v1.md`: system message and layout.
  - `app/agents/prompt.py`: `render_prompt(context, hint, marker)` and `fence(text,
    marker, label)`. Untrusted text between per-request markers, marker and delimiter
    strings removed from the text, limits on log lines and total size, `redact_secrets`
    on the finished prompt. The renderer takes no settings.
  - README: what is sent to OpenAI when `LLM_PROVIDER=openai`.

  Tests: `tests/test_prompt.py`. Property: for any log and event text, the text cannot
  leave its fence and the prompt contains nothing `redact_secrets` would change.

  *Covers: R4*

- [x] 5. **P3-T05 — Reliability and cost** *(owner: implementation)*

  - Timeout and output limit on every call; SDK retries off; one retry by the provider
    for timeout, connection error, 429 and 5xx; none for 401, 403, 400, 404, 422.
  - Call counter per incident, never above `MAX_LLM_CALLS_PER_INCIDENT`.
  - `analyze`: on `LLMUnavailableError` use the hint with `source="fallback"`.
  - `may_auto_apply` returns False for a fallback diagnosis, for any threshold.
  - `llm_called` events (model, prompt version, attempt, duration, tokens, outcome).
  - Settings `LLM_TIMEOUT_SECONDS`, `LLM_MAX_OUTPUT_TOKENS`,
    `MAX_LLM_CALLS_PER_INCIDENT`.

  Tests: `tests/test_llm.py`, `tests/test_analyze.py`. Properties: the call budget holds
  for any sequence of failures; a fallback is never applied without approval.

  *Covers: R5, R9.1, R9.2, R9.3, R10.1*

- [x] 6. **P3-T06 — Escalation** *(owner: implementation; haunted UI state: Kiro in Phase 5)*

  - `IncidentStatus.escalated`. `summarize` ends `escalated` when no action is left and
    the workload is not healthy, with the reason; `failed` is left for a broken run.
  - The report gets "Why Argus did not act"; an `escalated` event carries the reason.
  - A target that is not a Deployment is escalated.
  - Plain UI: the status with the label "Needs a human", the reason, the source of the
    diagnosis and the guardrail notes in the case file.
  - `GET /api/v1/health` reports `llmModel`.
  - The foundation spec's "Terminal status per path" is updated in the same commit.

  Tests: `tests/test_escalation.py`, frontend tests. crash-wraith ends `escalated` with
  the pattern rules and with a recorded LLM answer that proposes a restart.

  *Covers: R6, R10.2, R10.3, R10.4*

- [x] 7. **P3-T07 — Recorded fixtures, no network, exit check** *(owner: implementation)*

  - `scripts/record_llm_fixtures.py`: records the response bodies for the four broken
    victims into `tests/fixtures/llm/`. Prints only the names of the files it wrote.
  - Autouse fixture in `tests/conftest.py` that fails any test opening a connection.
  - Fixtures for the failure cases: timeout, 429, 500, invalid structure, cut-off
    answer, refusal.
  - `tests/test_phase3_integration.py`: the five victims through the whole application,
    with the recorded answers and with `FakeLLM`.
  - `make secret-scan` on the branch before the push: no key, no identifier.

  Manual, with the key: run the recorder once; then the exit criteria below on the kind
  cluster.

  *Covers: R7*

- [x] 8. **P3-T08 — Fifth victim: frozen-specter** *(owner: implementation, cluster files included as in Phase 2)*

  - `cluster/victims/frozen-specter.yaml`: serves, stops responding 240 seconds after
    each start (since Phase 5: only after its first deployment; a restart heals it for
    good), readiness probe, no liveness probe, `Recreate` strategy. A patch that
    sets `FREEZE_REQUESTED_AT` freezes it at once (for the chaos panel of P5-T05); a
    restart after that still heals it.
  - Property test: the severity of an incident never changes the route.
  - Alert rule `ArgusContainerNotResponding` (running, not ready, 2 minutes) and the
    extended inhibit rule; `make monitoring-up` applies both.
  - Built-in demo data: the fifth app in `kubernetes_fake.py` and `FakeMetricsClient`;
    scenario `not_responding` in the manual trigger and in the plain UI.
  - The recorded cluster in `tests/kube_fixtures.py` gains the frozen pod as the kind
    cluster reports it.
  - README: the victim table and the table of what Argus does.

  Verify on the kind cluster: the app freezes, stays `Running` with zero restarts, the
  alert fires, and none of the other victims trips the new rule.

  *Covers: R8, R10.5*

## Notes

- The guardrails are the heart of this phase. They are built and tested before the
  first real LLM call is made (task 3 before the manual part of task 7).
- Tests changed on purpose: every Phase 1 and 2 test that expects crash-wraith to be
  restarted, a 256Mi proposal, or status `failed` for "no fix proposed" is rewritten
  to the new rules in the task that changes the behaviour.
- The plain UI changes are the minimum that keeps the dashboard truthful. The haunted
  versions of the new states are Kiro's in Phase 5 (design.md has "Not responding").

## Exit criteria

With `LLM_PROVIDER=openai` on the kind cluster (`make cluster-up`, `make monitoring-up`,
`make victims-up`, `make dev-cluster`), through OpenRouter
(`OPENAI_BASE_URL=https://openrouter.ai/api/v1`, `OPENAI_MODEL=openai/gpt-4o-mini`), and
`DRY_RUN=true`:

1. `memory-zombie`: diagnosed as out of memory; `set_memory_limit` from 64Mi to 128Mi
   (one doubling) is proposed and waits for approval.
2. `cursed-release`: diagnosed as a bad release; `rollback_deployment` is proposed and
   waits for approval.
3. `crash-wraith`: ends `escalated` with no fix; the reason says the app exits by
   itself and a restart cannot help.
4. `frozen-specter`: diagnosed as a hung process; `restart_deployment` is approved
   automatically (a dry run in this phase).
5. Each incident shows `source: llm`, the model and the prompt version, and one
   `llm_called` event per call; no incident needed more than
   `MAX_LLM_CALLS_PER_INCIDENT` calls.
6. With an invalid API key in the backend's environment (every call fails with 401),
   the same four incidents end the same way from the fallback, except that the restart
   of `frozen-specter` waits for approval; each incident says the LLM was unavailable.
7. With `LLM_PROVIDER=fake` and no key: `make dev` shows the same four outcomes on the
   built-in data.
8. `make backend-check`, `make frontend-check` and `make secret-scan` pass; CI is green;
   the key appears in no file, log, fixture or commit.

Tag: `phase-3-analyzer`

## Result (November 23)

All eight tasks are done. The tasks were committed one by one, but the boxes were
ticked only here, at the end of the phase.

Exit check on the kind cluster, `DRY_RUN=true`, through OpenRouter with
`openai/gpt-4o-mini` and prompt `diagnosis.v4`:

| # | Criterion | Result |
|---|---|---|
| 1 | memory-zombie: memory fix 64Mi to 128Mi, waits for approval | met; the model wrote the value as `128Mi}],`, the guardrails set 128Mi and said so |
| 2 | cursed-release: rollback, waits for approval | met (under v3 the model also set `escalate`, and nothing was proposed; v4 fixed the prompt) |
| 3 | crash-wraith: escalated, "exits by itself", "a restart cannot help" | met; the reason comes from the evidence, not from the model's words |
| 4 | frozen-specter: hung process, restart approved automatically | met, under a critical alert, and after a node restart had given the pod two restarts |
| 5 | source, model, prompt version, one `llm_called` event per call | met; one call each |
| 6 | a key the provider refuses (401): same outcomes from the fallback, frozen-specter waits | met; no retry for 401, every incident says the LLM gave no usable answer |
| 7 | `LLM_PROVIDER=fake`: same outcomes on the built-in data | met |
| 8 | gates green, the key in no file, log, fixture or commit | gates green; the API, events and server logs hold no key and no provider text; secret scan and CI at the push |

What the exit check changed: the hung-process rule ("not in a crash loop" instead of
"never restarted"), prompt v3 and v4, and the evidence-based reason for an app-caused
crash loop. Each is in the design and has a test.

