# Implementation Plan: Phase 4 — Real fixes

## Overview

A task is done only when `make backend-check` passes (ruff, mypy strict, full pytest
suite) for backend tasks, and `make frontend-check` for the plain UI parts.

Task IDs and owners follow `.kiro/steering/roadmap.md`. `DRY_RUN` stays true by default;
the tests that write use the recorded cluster, never a real one. The access code comes
first, so that no build of this phase can apply a real fix without it.

## Task Dependency Graph

```json
{
  "waves": [
    {
      "id": 1,
      "tasks": ["10"],
      "note": "The access code and the startup checks exist before any real write"
    },
    {
      "id": 2,
      "tasks": ["1"],
      "note": "Real writes, snapshots and the bounds against the live state"
    },
    {
      "id": 3,
      "tasks": ["5", "2"],
      "note": "Intents around every write; the action records in the incident"
    },
    {
      "id": 4,
      "tasks": ["3", "4", "6"],
      "note": "Verification, cooldown and the audit trail use the intents and records"
    },
    {
      "id": 5,
      "tasks": ["8", "7"],
      "note": "Notifications and RBAC do not depend on each other"
    },
    {
      "id": 6,
      "tasks": ["9"],
      "note": "The early hosted deploy, by the owner"
    },
    {
      "id": 7,
      "tasks": ["11"],
      "note": "Added after the first exit check: messages in plain words"
    },
    {
      "id": 8,
      "tasks": ["12"],
      "note": "Telegram as a channel, with threads"
    },
    {
      "id": 9,
      "tasks": ["13"],
      "note": "Approve or reject in Telegram"
    }
  ]
}
```

## Tasks

- [x] 10. **P4-T10 — Access code and startup checks** *(owner: implementation)*

  - Settings `ACCESS_CODE`, `DEMO_MODE`; `validate_safety_settings` at startup:
    `DRY_RUN=false` needs `KUBERNETES_MODE=real`; `DRY_RUN=false` or `DEMO_MODE=true`
    needs an access code of 12 or more characters; `DEMO_MODE=true` needs
    `WEBHOOK_TOKEN`; a warning for `DRY_RUN=false` without `WEBHOOK_TOKEN`.
  - `require_access_code` on the manual trigger and the decision endpoint (header
    `X-Access-Code`, constant-time comparison, one 401 body).
  - Health: `accessCodeRequired`, `demoMode`.
  - Plain UI: a field for the code, kept for the browser session, sent with decisions
    and manual investigations.

  Tests: `tests/test_access_code.py`, frontend tests. Property 7.

  *Covers: R9, R1.7*

- [x] 1. **P4-T01 — Real writes** *(owner: implementation)*

  - `DeploymentSnapshot`, `read_snapshot`, `snapshot_changes`.
  - The four writes as final template methods; `RealKubernetesClient` patches with an
    explicit content type and the field manager `argus-agent`; the fake client refuses.
  - `app/actions/bounds.py`: `check_bounds` against the live Deployment.
  - `execute_action` returns an `ActionRecord`: dry run (no cluster call), applied,
    refused, failed or uncertain.
  - `apply_fix` sets `fix_outcome`; `summarize` ends a refused or uncertain fix
    `escalated` with its reason and a rejected write `failed`, so no build reports a
    fix that was not made as resolved.

  Tests: `tests/test_kubernetes_writes.py`, `tests/test_bounds.py`, `tests/test_actions.py`.
  Property 2; Property 1 for `execute_action`.

  *Covers: R1, R2.1, R2.4*

- [x] 5. **P4-T05 — A fix runs at most once** *(owner: implementation)*

  - Table `action_intent`; `claim_intent`, `complete_intent`, `intents_of`.
  - `apply_fix` claims before each write and completes after it; reuses an applied
    record; ends `uncertain` for a started one.
  - Startup recovery closes interrupted incidents with a note built from their intents,
    naming the applied actions (`fixing` and `verifying` join with P4-T03).
  - Schema version 3: the table, and the incident columns of the whole phase
    (`decided_by`, `decided_at`, `actions`, `verification`, filled by P4-T06, T02 and
    T03), so `make db-reset` is needed once.

  Tests: `tests/test_intents.py`, `tests/test_hardening.py`. Property 3.

  *Covers: R5*

- [x] 2. **P4-T02 — Snapshots in the incident** *(owner: implementation)*

  - `Incident.actions` (JSON list of ActionRecord); the API returns them; the report
    lists the changes field by field.
  - Plain UI: "What Argus changed" in the case file.

  Tests: `tests/test_agent_runner.py`, `tests/test_api.py`, frontend tests.

  *Covers: R2.2, R2.3, R11.2*

- [x] 3. **P4-T03 — Verification** *(owner: implementation)*

  - Node `verify` after `apply_fix`; settings `VERIFY_TIMEOUT_SECONDS`,
    `VERIFY_STABLE_SECONDS`; `Incident.verification`.
  - Statuses `fixing` and `verifying` from task-start events
    (`stream_mode=["updates", "tasks"]`); startup recovery closes them too. The
    events that announce them (`fix_started`, `verification_started`) and
    `verification_finished` come with them.
  - `summarize`: `resolved` only when verified; `escalated` when not recovered (a
    rejected write is already `failed`, since P4-T01).
  - Plain UI: the two statuses and the verification result.

  Tests: `tests/test_verify.py`, `tests/test_agent_graph.py`, `tests/test_agent_runner.py`.
  Property 5.

  *Covers: R3, R11.1*

- [x] 4. **P4-T04 — Cooldown** *(owner: implementation)*

  - `last_applied_fix`; `propose_fix` sets `held_back`; `may_auto_apply(...,
    held_back)`; setting `FIX_COOLDOWN_MINUTES`; the report and the case file say why.
  - `Incident.held_back`, returned by the API and shown in the approval dialog.
    Schema version 4.
  - Found in the exit check: a fix for an alert whose pod Argus cannot see is held
    back too (`reason: pod_not_found`).
  - Found in the exit check: the model proposed restarting a pod that was running and
    ready. The guardrails now drop a restart of a ready pod, and the evidence warns
    when the alert's pod was replaced.
  - Found in the live run with Telegram: an alert about a pod the fix had replaced,
    delivered after the fix, went to a human although the app was healthy. Such an
    alert is now closed as already over, without the model (`alert_already_over`).

  Tests: `tests/test_cooldown.py`, `tests/test_unseen_pod.py`,
  `tests/test_guardrails.py` (a ready pod is never restarted; Property 1 checks it for
  every kept restart), `tests/test_already_over.py`, `tests/test_phase4_integration.py`
  (an alert about a replaced pod is already over; an alert about a ready pod restarts
  nothing). Property 4.

  *Covers: R4*

- [x] 6. **P4-T06 — Audit trail** *(owner: implementation)*

  - `DecisionRequest.approver`; `Incident.decided_by`, `decided_at`.
  - Events `decision_recorded` and `action_finished` (`fix_started`,
    `verification_started` and `verification_finished` since P4-T03).
  - Plain UI: the approver's name in the approval dialog; the events in the timeline.
  - README: the name is a record, not an authentication.

  Tests: `tests/test_api.py`, `tests/test_agent_runner.py`, frontend tests.

  *Covers: R6*

- [x] 8. **P4-T08 — Notifications** *(owner: implementation)*

  - `app/integrations/notify.py`, `Clients.notifier`; settings
    `NOTIFY_SLACK_WEBHOOK_URL`, `NOTIFY_WEBHOOK_URL`, `PUBLIC_BASE_URL`.
  - The runner notifies on `awaiting_approval`, `escalated` and `failed`, with a 5-second
    limit; events `notification_sent` and `notification_failed`.

  Tests: `tests/test_notify.py` (mocked HTTP). Property 6.

  *Covers: R8*

- [x] 7. **P4-T07 — RBAC** *(owner: implementation, manifest review by Kiro)*

  - `deploy/argus-rbac.yaml` (no ClusterRoleBinding), `cluster/rbac/rolebinding-crypt.yaml`,
    `make rbac-check`.

  Tests: `tests/test_rbac_manifest.py` (the manifest, parsed); `make rbac-check` on the
  kind cluster.

  *Covers: R7*

- [ ] 9. **P4-T09 — Early hosted deploy** *(owner: the project owner, with Kiro manifests
  and the backend image)*

  Needs the hosting decision. Not part of the code of this phase.

- [x] 11. **P4-T11 — Messages in plain words** *(owner: implementation)*

  - `app/integrations/messages.py`: `compose(incident, settings)`; the message table of
    the design.
  - `approval_reasons` in the registry; `may_auto_apply` uses it.
  - The runner also notifies on `resolved` and `rejected`; Slack and the generic webhook
    carry the new text.
  - Plain UI: the timeline names Telegram.

  Tests: `tests/test_messages.py`, `tests/test_notify.py`, `tests/test_actions.py`.
  Property 8.

  *Covers: R8.1, R12.1–12.5*

- [x] 12. **P4-T12 — Telegram** *(owner: implementation)*

  - Settings `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `TELEGRAM_APPROVER_IDS`.
  - `app/integrations/telegram.py`; Telegram in the notifier, with buttons and threads.
  - The token kept out of every log line.
  - `make telegram-check`; README and `.env.example`.

  Tests: `tests/test_telegram.py`.

  *Covers: R12.6, R12.9, R12.10, R10.7*

- [x] 13. **P4-T13 — Approve in Telegram** *(owner: implementation)*

  - `claim_decision` shared with `POST /decision`.
  - `TelegramApprovals`, started with the application; answers, buttons removed,
    replies in the thread.

  Tests: `tests/test_telegram_approvals.py`. Property 9.

  *Covers: R12.7, R12.8, R12.10*

## Notes

- Tests changed on purpose: those that expect `execute_action` to return
  `{"status": "dry_run", ...}` now read the record; those that expect `apply_fix` to set
  `resolved` now read `fix_outcome` (P4-T01) and go through `verify` (P4-T03).
- `make db-reset` is needed once after this phase (schema version 4).

## Exit criteria

On the kind cluster with `DRY_RUN=false`, `ACCESS_CODE` set, `LLM_PROVIDER=openai`
through OpenRouter:

1. memory-zombie: approved (with a name and the access code), the memory limit becomes
   128Mi, the verification sees it healthy, `resolved`; it stays up.
2. cursed-release: approved, rolled back to the healthy revision, verified, `resolved`.
3. crash-wraith: `escalated` with no action, as in Phase 3.
4. frozen-specter: restarted automatically, verified healthy, `resolved`; when it freezes
   again a few minutes later, the new incident waits for approval (cooldown).
5. Each fix shows its snapshots and changes; the timeline shows every step, with the
   approver's name.
6. A message arrives on the configured webhook with a working link to the incident.
7. Without the access code, a decision is refused with 401.
8. With `DRY_RUN=true` (the default) nothing is written, as before.
9. `make backend-check`, `make frontend-check`, `make secret-scan` and `make rbac-check`
   pass; CI is green.
10. In Telegram: frozen-specter's automatic fix arrives as one message that says what
    happened and what was done; memory-zombie's request arrives with Approve and Reject;
    the owner's press approves it, and the reply in the same thread says it is healthy;
    a second press changes nothing.

Tag: `phase-4-executor`

## Result (November 23)

All tasks of the code are done; P4-T09, the hosted deploy, waits for the hosting
decision. The tasks were committed one by one, each ticked in its own commit.

Exit check on the kind cluster, through OpenRouter with `openai/gpt-4o-mini`, in three
runs: live fixes with the dashboard, a dry run, and live fixes with Telegram.

| # | Criterion | Result |
|---|---|---|
| 1 | memory-zombie: approved, 64Mi to 128Mi, verified, resolved | met twice: approved on the dashboard (healthy 25.2 s after the fix), and with a press in Telegram (healthy 25.1 s after); the change carries the field manager `argus-agent` |
| 2 | cursed-release: rolled back, verified, resolved | met twice: back to the pod template of its last healthy revision; in Telegram the owner approved 3 s after the request, healthy 25.1 s after the fix |
| 3 | crash-wraith: escalated, nothing written | met in every run: "exits by itself with code 1; a restart cannot help" |
| 4 | frozen-specter: restarted by itself; the next freeze waits | met twice: restarted, healthy 25.1 s later; it froze again 7 minutes after, and the new incident waited (cooldown), in Telegram with its buttons |
| 5 | snapshots, changes, timeline with the approver | met; a Telegram decision is recorded as "<name> (Telegram)" |
| 6 | a message with a working link | met: the link opens the incident through the dashboard (200) and its API (200) |
| 7 | 401 without the access code | met, for a missing and a wrong code alike |
| 8 | `DRY_RUN=true` writes nothing | met: an automatic restart and two approved medium fixes in a dry run left generation, memory limit, image and restart time as they were; the messages said "Dry run … nothing was changed" |
| 9 | checks pass; CI green | 1,626 backend tests and 97 frontend tests, ruff and mypy strict clean; gitleaks found no leak in the branch; `make rbac-check` 29/29; CI after the push |
| 10 | Telegram | met: four apps, four conversations; two approvals by the owner's press, each answered at once in the thread and followed by the result; the cooldown's request arrived with its buttons |

Found in the exit check, each fixed in its own commit before the phase ended:

- An alert about a pod deleted a moment before, with no current pod to see: the
  restart was applied to an app that was only starting. Now such a fix waits for a
  human (`2af8567`).
- An alert about a replaced pod, whose healthy successor the model still called "not
  responding": a restart was proposed and held only by the cooldown. Now a pod that is
  running and ready is never restarted (`ed7162d`).
- An alert about the pod a fix had replaced, delivered a minute after the fix: the
  owner was told the app "needs a human" while it was healthy. Now such an alert is
  closed as already over, without asking the model (`c0ff9f5`); confirmed on the
  cluster.
