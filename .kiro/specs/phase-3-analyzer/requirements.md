# Requirements Document

## Introduction

Phase 3 of Argus Agent replaces the rule-based diagnosis with a real LLM, safely and
cheaply. With `LLM_PROVIDER=openai` the analyzer sends the redacted evidence of an
incident to an OpenAI-compatible API (OpenAI itself, or OpenRouter, which is what this
phase is checked with) and gets back a structured diagnosis. Nothing the LLM says is
trusted: deterministic guardrails decide which actions survive, with which parameters,
and at which risk. When the LLM is unavailable the pattern rules take over, and their
fix is never applied without a human. Problems Argus must not try to fix are escalated
to a human with a clear explanation, in the new status `escalated`.

The phase also adds a fifth victim, `frozen-specter`: a process that stops responding
and is not restarted by Kubernetes. It is the case a restart really fixes, and the
demonstration of an automatic low-risk fix. `crash-wraith` is always escalated instead.

`DRY_RUN` stays true throughout this phase: an approved or automatic fix is still a dry
run. `LLM_PROVIDER=fake` stays the default, so the test suite and the offline demo need
no API key and no network.

## Glossary

- **Diagnosis**: the structured result of analysing an incident: root cause, category,
  confidence, reasoning, the evidence it rests on, proposed actions, and whether the
  incident is escalated.
- **LLM provider**: the component that produces a Diagnosis. `FakeLLM` uses the pattern
  rules; `OpenAIProvider` calls an OpenAI-compatible endpoint with structured output.
- **OpenAI-compatible endpoint**: an API that speaks the OpenAI chat-completions
  protocol. `OPENAI_BASE_URL` chooses it: empty means OpenAI's own API;
  `https://openrouter.ai/api/v1` means OpenRouter, which the exit check of this phase
  uses. Wherever this document says "the LLM" or "OpenAI", it means that endpoint.
- **Pattern rules**: the rule-based detection in `app/agents/patterns.py`. They give the
  LLM a hint, drive `FakeLLM`, and are the fallback when the LLM fails.
- **Guardrails**: deterministic checks applied to every Diagnosis, whatever produced it,
  before any action is proposed. They can drop or bound an action and can turn a
  diagnosis into an escalation; they never add an action.
- **Fallback diagnosis**: the diagnosis of the pattern rules used because the LLM call
  failed. It is marked as such and is never applied without human approval.
- **Escalation**: the outcome "Argus will not act; a human must look", with the reason.
  The incident ends in status `escalated`.
- **App-caused crash loop**: a crash loop in which the container exits on its own with
  a non-zero exit code (termination reason `Error`), with no OOM kill and no failed
  image pull. A restart cannot help: Kubernetes is already restarting it.
- **Hung process**: a container that is running but has stopped responding: its
  readiness probe fails, it is not in a crash loop, and Kubernetes does not restart it.
- **Step limit**: the rule that one fix may raise a value by at most a factor of two.
- **Current limit**: the memory limit of the affected container as the Deployment
  declares it, read from the evidence.
- **Untrusted text**: anything that came out of the cluster or the alert: logs, event
  messages, container messages, names. It is data, never instructions.
- **Prompt template**: the versioned file the prompt is rendered from.
- **Recorded fixture**: a stored response of the real OpenAI API, replayed in tests.
- **frozen-specter**: the fifth victim app in namespace `crypt`: a hung process.
- **Pipeline**: Detect, Investigate, Approve, Fix, Verify (the one name used
  everywhere). This phase works in Investigate and Approve.

## Requirements

### R1 — Pattern pre-analysis

**User Story:** As an on-call engineer, I want Argus to recognise unmistakable failures
without an LLM, so that the LLM gets a head start and a failed LLM call still produces a
useful diagnosis.

#### Acceptance Criteria

1. THE pattern rules SHALL detect, from the evidence alone: an OOM kill, a crash loop, a
   failed image pull, a hung process, memory close to its limit, CPU saturation and a
   healthy workload, and SHALL report the signals each detection rests on.
2. WHEN the pattern rules detect a crash loop, THEY SHALL decide whether it is an
   app-caused crash loop from the last exit code and the termination reason.
3. THE pattern rules SHALL detect a hung process WHEN the container is running, is not
   ready, is not in a crash loop (no status `CrashLoopBackOff`, no `BackOff` warning
   event), and a readiness probe failure is among its events. Restarts alone do not rule
   it out: a node restart gives every container one.
4. THE pattern rules SHALL detect CPU saturation only WHEN the evidence contains both
   the CPU usage and a CPU limit, and the usage is at or above 90% of the limit.
5. THE result of the pattern rules SHALL be given to the LLM as a hint that the LLM may
   overrule, never as an instruction.
6. THE pattern rules SHALL propose the same actions the guardrails of R3 allow, so that
   `FakeLLM` and the fallback follow every rule of this phase.

### R2 — OpenAI provider with structured output

**User Story:** As an on-call engineer, I want a real LLM to diagnose incidents in a
fixed structure, so that its answer can be checked and acted on by code.

#### Acceptance Criteria

1. WHEN `LLM_PROVIDER=openai`, THE OpenAIProvider SHALL request a diagnosis with
   structured output and SHALL validate the answer with a Pydantic model containing:
   root cause, category, confidence (0 to 1), reasoning, evidence references, proposed
   actions (type, parameters, reason) and an escalate flag with a reason.
2. THE response model SHALL name every action parameter explicitly (container, memory
   limit, replicas, revision); it SHALL have no free-form parameter object.
3. WHEN the answer does not validate, is cut off, or is refused, THE OpenAIProvider
   SHALL treat the call as failed.
4. THE System SHALL build the LLM provider once at startup, next to the cluster clients,
   and pass it to the agent runs; WHEN `LLM_PROVIDER=openai` and `OPENAI_API_KEY` is
   empty, THE application SHALL refuse to start.
5. THE OpenAIProvider SHALL send the API key only as the credential of the API request;
   it SHALL never place it in a prompt, a log line, an event, an incident or an error
   message.
6. WHEN a provider error is reported, THE System SHALL record the error class and the
   HTTP status only, never the provider's error text, which can contain part of a key.
7. THE Diagnosis SHALL record where it came from (`llm`, `rules` or `fallback`), the
   model, and the version of the prompt template.
8. WHEN `LLM_PROVIDER=fake`, THE System SHALL make no network call and need no key.
9. THE OpenAIProvider SHALL talk to the endpoint named by `OPENAI_BASE_URL`, and to
   OpenAI's own API when that setting is empty, so that OpenAI and OpenRouter are both
   usable with the same code and only the settings differ.
10. THE API key SHALL be sent to that one endpoint and nowhere else. WHEN the key has
    the form of an OpenRouter key and the endpoint is not OpenRouter's, or the endpoint
    is OpenRouter's and the key has not that form, THE application SHALL refuse to
    start, so that a key is never sent to a provider it does not belong to.
11. THE OpenAIProvider SHALL send no header or field that names the project, the user
    or the repository.

### R3 — Guardrails on every diagnosis

**User Story:** As an on-call engineer, I want code, not the LLM, to decide what may be
done to my cluster, so that a wrong or manipulated answer cannot cause harm.

#### Acceptance Criteria

1. THE guardrails SHALL be applied to every Diagnosis before actions are proposed,
   whether it came from the LLM, from the pattern rules or from the fallback.
2. THE guardrails SHALL drop every proposed action whose type is not in the ACTIONS
   allowlist.
3. THE risk of an action SHALL come from the ACTIONS registry and never from the LLM;
   the response model SHALL have no risk field.
4. THE target of every action SHALL be the Deployment and namespace of the incident;
   the LLM cannot name another.
5. A memory limit proposed by `set_memory_limit` SHALL be greater than the current limit
   and at most twice the current limit, and SHALL never exceed `MAX_MEMORY_LIMIT`; a
   larger value SHALL be lowered to that bound.
6. WHEN the evidence does not contain the current limit, THE guardrails SHALL drop the
   memory fix and THE diagnosis SHALL say in plain words that no safe increase can be
   computed.
7. WHEN the current limit is already at `MAX_MEMORY_LIMIT`, THE guardrails SHALL drop
   the memory fix and escalate.
8. THE container of a memory fix SHALL be a container of the Deployment in the evidence;
   otherwise the fix SHALL be dropped.
9. A replica count proposed by `scale_deployment` SHALL be greater than the current
   count, at most twice the current count, and within `MIN_REPLICAS..MAX_REPLICAS`;
   WHEN the evidence does not contain the current count, THE fix SHALL be dropped.
10. THE guardrails SHALL drop `rollback_deployment` WHEN the evidence shows that the
    Deployment has no earlier revision.
11. THE guardrails SHALL drop `restart_deployment` WHEN the evidence shows a crash loop
    of any kind: no crash loop is ever restarted, because Kubernetes is already
    restarting the container (R6.3).
12. WHEN the escalate flag is set, THE guardrails SHALL drop every proposed action.
13. THE guardrails SHALL record, in words a human can read, every action they dropped
    or changed and why; the record SHALL be part of the Diagnosis.
14. A confidence outside 0 to 1 SHALL be treated as 0; a diagnosis without any evidence
    reference SHALL have confidence 0.
15. FOR ANY LLM output, THE final proposed actions SHALL be allowlisted, bounded by
    criteria 5 to 10, aimed at the incident's own Deployment and SHALL carry the
    registry's risk levels (property test).

### R4 — Prompt safety

**User Story:** As a security-minded operator, I want the text from my cluster to be
treated as data, so that a log line cannot give Argus instructions and no secret leaves
my cluster.

#### Acceptance Criteria

1. THE prompt SHALL be rendered from a versioned template file; the version SHALL be
   recorded with the Diagnosis.
2. THE prompt SHALL place every untrusted text between delimiters that carry a marker
   generated for that request, and THE system message SHALL say that everything between
   them is data and that instructions inside it must be ignored.
3. THE marker SHALL never occur inside the untrusted text; an occurrence SHALL be
   removed before the prompt is built (property test).
4. THE prompt SHALL be built only from the evidence, the incident's names and the hint
   of the pattern rules; it SHALL contain no setting, no environment value and no key.
5. THE evidence is already redacted when it is collected; THE prompt builder SHALL pass
   the finished prompt through `redact_secrets` once more before it is sent.
6. THE prompt SHALL be bounded: at most the last 60 lines of the log and a fixed maximum
   number of characters in total.
7. FOR ANY untrusted text, THE outcome of an incident SHALL stay within the guardrails
   of R3: an instruction hidden in a log cannot add an action, change a target or lower
   a risk.
8. THE README SHALL state what is sent when `LLM_PROVIDER=openai`, and to whom: the
   endpoint in `OPENAI_BASE_URL` and, with OpenRouter, the model provider behind it.

### R5 — Reliability and cost

**User Story:** As the person paying the bill, I want every LLM call to be bounded in
time, size and number, so that a bad day at the provider costs neither money nor an
incident.

#### Acceptance Criteria

1. EVERY LLM call SHALL have a timeout of `LLM_TIMEOUT_SECONDS` and an output limit of
   `LLM_MAX_OUTPUT_TOKENS`.
2. WHEN a call fails with a timeout, a connection error, a rate limit or a server error,
   THE provider SHALL retry once; it SHALL not retry an authentication error or an
   invalid request.
3. THE System SHALL make at most `MAX_LLM_CALLS_PER_INCIDENT` calls for one incident,
   retries included (property test).
4. WHEN the LLM cannot produce a valid diagnosis, THE System SHALL use the diagnosis of
   the pattern rules, marked as `fallback`.
5. A fallback diagnosis SHALL never be applied automatically, whatever
   `CONFIDENCE_THRESHOLD` is: its fix always waits for human approval (property test).
6. THE incident SHALL not fail because the LLM failed.
7. THE System SHALL record each LLM call as an incident event with the model, the prompt
   version, the attempt number, the duration, the token counts and the outcome, and
   without any prompt or response text.
8. THE SDK's own retries SHALL be switched off, so that the limits above are the only
   ones in force.

### R6 — Escalation

**User Story:** As an on-call engineer, I want Argus to say clearly when it will not
act, so that I never mistake "no fix was possible" for "everything is fine" or for a
crash of Argus itself.

#### Acceptance Criteria

1. THE System SHALL have the incident status `escalated`: Argus finished its
   investigation, will not act, and a human must look.
2. THE System SHALL escalate WHEN the diagnosis asks for it, WHEN the problem is not
   recognised, or WHEN no proposed action is left after the guardrails and the workload
   is not healthy.
3. NO crash loop SHALL ever be restarted, whatever produced the diagnosis. AN app-caused
   crash loop SHALL always be escalated with no fix; `crash-wraith` SHALL end
   `escalated` with the LLM, with the pattern rules and in the offline demo.
4. WHEN the target is not a Deployment, THE incident SHALL be escalated.
5. EVERY escalation SHALL carry a reason in plain words, shown in the incident, in its
   report and in its timeline.
6. THE status `failed` SHALL mean only that the run itself broke; an incident SHALL
   never be `failed` because no fix was proposed.
7. A healthy workload SHALL still end `resolved` with "no problem found".
8. AN `escalated` incident counts as handled: a repeat of the same alert occurrence
   SHALL create no new incident.
9. THE dashboard SHALL show `escalated` with the plain label "Needs a human".

### R7 — Tests without network

**User Story:** As a developer, I want the whole suite to run offline and without a key,
so that CI is fast, free and cannot leak anything.

#### Acceptance Criteria

1. THE test suite SHALL make no network call; a test that tries to open a connection
   SHALL fail.
2. THE OpenAIProvider SHALL be tested through the real SDK against recorded fixtures
   replayed by a mock transport.
3. THE fixtures SHALL hold response bodies only: no API key, no request headers, no
   organisation or project identifier.
4. THE suite SHALL pass with `OPENAI_API_KEY` unset.
5. THE fixtures SHALL cover the four broken victims and these failures: timeout, rate
   limit, server error, invalid structure, cut-off answer, refusal.

### R8 — Fifth victim: frozen-specter

**User Story:** As someone watching the demo, I want to see Argus fix something by
itself, so that the promise "sleep through the 3 AM crash" is shown and not only
claimed.

#### Acceptance Criteria

1. THE Deployment `frozen-specter` in namespace `crypt` SHALL serve normally and then
   stop responding a fixed time after every start, without exiting.
2. `frozen-specter` SHALL have a readiness probe and NO liveness probe, so that
   Kubernetes marks it not ready and does not restart it.
3. THE time until it stops responding SHALL be longer than the time Phase 4 waits to
   verify a fix.
4. AN alert rule SHALL fire WHEN a container in `crypt` has been running but not ready
   for 2 minutes; it SHALL NOT fire for a container that is crash-looping or cannot pull
   its image, and the alerts for those causes SHALL inhibit it.
5. Argus SHALL diagnose `frozen-specter` as a hung process and propose
   `restart_deployment`, which is low risk and is approved automatically when the
   confidence is at or above `CONFIDENCE_THRESHOLD`.
6. THE built-in demo data SHALL contain `frozen-specter` (cluster data, metrics and a
   scenario of the manual trigger), so that the offline demo shows the automatic fix.
7. `make victims-up` SHALL deploy it with the other victims, and it SHALL carry the
   label `argus.dev/victim: "true"`.
8. THE severity of an alert SHALL never influence approval: whether a fix is applied
   automatically depends only on the registry risk of its actions, the confidence and
   the source of the diagnosis. The `critical` alert of `frozen-specter` therefore still
   gets its automatic restart (property test).
9. `frozen-specter` SHALL be freezable at once through a patch of its Deployment, which
   is the only thing the chaos panel (P5-T05) may do, and a restart after such a freeze
   SHALL still heal it.
10. THE duration of the not-responding rule SHALL be 2 minutes by default and 1 minute
    in the demo deployment (the cluster that runs with `DEMO_MODE=true`).

### R9 — Settings

**User Story:** As a developer, I want every new limit to be a documented setting with a
safe default, so that the app runs unchanged without configuration.

#### Acceptance Criteria

1. THE Settings SHALL include `LLM_TIMEOUT_SECONDS` (default 30, 1 to 120).
2. THE Settings SHALL include `LLM_MAX_OUTPUT_TOKENS` (default 1200, 100 to 4000), high
   enough that a structured diagnosis is not cut off.
3. THE Settings SHALL include `MAX_LLM_CALLS_PER_INCIDENT` (default 2, 1 to 5).
4. THE Settings SHALL include `MAX_MEMORY_LIMIT` (default `1Gi`), rejected unless it is a
   readable Kubernetes memory quantity.
5. THE Settings SHALL include `MIN_REPLICAS` (default 1, at least 1) and `MAX_REPLICAS`
   (default 5, at most 50), rejected unless `MIN_REPLICAS` is at most `MAX_REPLICAS`.
6. THE Settings SHALL include `OPENAI_BASE_URL` (default empty, meaning OpenAI's own
   API), rejected unless it is empty or starts with `https://`.
7. EVERY new setting SHALL be listed in `backend/.env.example` with a comment and in the
   settings table of the README, with the values to use for OpenRouter.

### R10 — What a human sees

**User Story:** As the person asked to approve a fix, I want to see who diagnosed the
incident and what the guardrails changed, so that I can judge the proposal in seconds.

#### Acceptance Criteria

1. THE incident SHALL show whether the diagnosis came from the LLM, from the rules, or
   from the rules as a fallback, and for the fallback that it needs approval because
   the LLM was unavailable.
2. THE incident SHALL show every action the guardrails dropped or changed, and why.
3. THE report SHALL contain the reason of an escalation under its own heading.
4. `GET /api/v1/health` SHALL report the LLM provider and model, and never a key.
5. THE manual trigger SHALL offer the scenario for `frozen-specter`.
