# Requirements Document

## Introduction

Phase 4 makes approved fixes real. Until now every fix was a dry run: Argus said what
it would change and changed nothing. In this phase, with `DRY_RUN=false`, Argus patches
the Deployment, records the state before and after, checks that the app recovered, and
reports honestly when it did not.

Because this is the first phase that changes a cluster, most of it is about doing so
safely: a fix runs at most once per incident, never outside its bounds, never twice in
a row on the same app without a human, and never without the access code when fixes
are live. Every action, decision and result becomes part of the incident's audit
trail, and people are notified when an incident needs them.

`DRY_RUN` still defaults to true. Everything of Phases 1 to 3 holds: the allowlist, the
registry's risk, the namespace guard, the guardrails, human approval for medium and high
risk, and the fallback that is never applied by itself.

After the first exit check the owner asked for one more thing before any UI work: a
conversation in Telegram or Slack. Argus fixes what is safe by itself and then says, in
plain words, what happened and what it changed; before a major fix it says what it
wants to do and asks, and in Telegram the answer is a button in the same chat (R12).

## Glossary

- **Fix**: the allowlisted actions of one incident, after the guardrails, once approved
  (by a human or automatically).
- **Write**: one call that changes a Kubernetes object. Argus only ever patches a
  Deployment; it never creates or deletes anything.
- **Snapshot**: the parts of a Deployment a fix can change or that show its health
  (revision, generation, replicas, ready replicas, and per container: image, memory and
  CPU requests and limits), and the time of the last restart.
- **Intent**: a record written before a write and completed after it. It is what makes a
  fix run at most once.
- **Verification**: after a real fix, watching the Deployment until the app is healthy
  or a time limit is reached.
- **Healthy** (after a fix): the rollout is complete, and every pod of the Deployment's
  current revision is running and ready and has not restarted during the stability
  window.
- **Cooldown**: the time after a fix that was really applied to a Deployment, during
  which no new fix for the same Deployment is applied without a human.
- **Approver**: the name a person types when deciding. The app has no user accounts;
  the name is a record, not an authentication.
- **Major fix**: a fix that waits for a human: any action of medium or high risk, or a
  fix held back (cooldown, a pod Argus cannot see), or one from the fallback diagnosis,
  or one below `CONFIDENCE_THRESHOLD`. Every other fix is applied by itself.
- **Telegram approver**: a Telegram user allowed to press Approve or Reject: one listed
  in `TELEGRAM_APPROVER_IDS`, or, when that list is empty, the owner of the private chat
  `TELEGRAM_CHAT_ID`. Telegram vouches for who pressed.
- **Access code**: a shared secret that every request able to change the cluster or to
  approve a change must carry when fixes are live or the app is a public demo.
- **Live mode**: `DRY_RUN=false`.
- **Pipeline**: Detect, Investigate, Approve, Fix, Verify (the one name used everywhere).
  This phase completes Fix and Verify.

## Requirements

### R1 — Real writes

**User Story:** As an on-call engineer, I want an approved fix to really change the
Deployment, so that Argus can resolve incidents and not only describe them.

#### Acceptance Criteria

1. WHEN `DRY_RUN=false` AND a fix is approved, THE System SHALL apply each action to the
   incident's Deployment with a patch: `restart_deployment` sets the pod template
   annotation `kubectl.kubernetes.io/restartedAt` to the current time in RFC 3339 form,
   as `kubectl rollout restart` does; `rollback_deployment` sets the pod template to that
   of the previous revision's ReplicaSet (or of the named earlier revision), as
   `kubectl rollout undo` does; `scale_deployment` sets the replica count;
   `set_memory_limit` sets one container's memory limit.
2. THE System SHALL never create, replace or delete a Kubernetes object, and SHALL
   change no field other than the ones listed in criterion 1.
3. WHEN `DRY_RUN=true`, THE System SHALL call no Kubernetes write API, for any incident
   and any decision (property test).
4. THE System SHALL read the Deployment again immediately before each write and SHALL
   refuse the write WHEN, against that live state, the change is outside the bounds of
   Phase 3: a memory limit not above the current one, above twice the current one or
   above `MAX_MEMORY_LIMIT`; a replica count not above the current one, above twice the
   current one or outside `MIN_REPLICAS..MAX_REPLICAS`; a rollback without an earlier
   revision; a container that does not exist.
5. `set_memory_limit` SHALL never leave a container's memory request above its new
   limit.
6. EVERY write SHALL name its patch type explicitly and SHALL carry the field manager
   `argus-agent`.
7. THE System SHALL refuse to start with `DRY_RUN=false` unless `KUBERNETES_MODE=real`:
   the built-in demo data cannot be changed.
8. A write that the cluster rejects SHALL end the incident `failed`, with the cluster's
   reason in the report, and SHALL NOT be retried.
9. WHEN the Deployment's revision at the time of the write differs from its revision in
   the incident's evidence, THE System SHALL refuse the fix and write nothing: it was
   made for what was running then.

### R2 — Snapshots

**User Story:** As an on-call engineer, I want to see exactly what a fix changed, so
that I can check it and undo it by hand if I need to.

#### Acceptance Criteria

1. FOR EACH write, THE System SHALL record a snapshot of the Deployment before the write
   and the Deployment as the cluster returned it after the write.
2. THE incident SHALL show, per action: the action, its parameters, whether it was
   applied, a dry run, refused or failed, both snapshots, and the times it started and
   ended.
3. THE report SHALL list what changed between the two snapshots, field by field.
4. A dry run SHALL be recorded as a dry run. It reads nothing from the cluster and
   changes nothing; the evidence already holds the Deployment's state.

### R3 — Verification

**User Story:** As an on-call engineer, I want Argus to check that a fix worked, so that
"resolved" means the app is healthy and not only that a patch was sent.

#### Acceptance Criteria

1. AFTER a fix with at least one applied write, THE System SHALL watch the Deployment
   until it is healthy or `VERIFY_TIMEOUT_SECONDS` have passed.
2. THE incident SHALL end `resolved` only WHEN the verification saw it healthy.
3. WHEN the app is not healthy in time, THE incident SHALL end `escalated`, with the
   reason "the fix was applied, but the app did not recover within N seconds" and what
   the verification last saw. (`failed` keeps meaning that the run itself broke.)
4. THE System SHALL make at most one fix attempt per incident and SHALL never retry a
   fix by itself.
5. WHILE a fix is applied, THE incident status SHALL be `fixing`; WHILE it is verified,
   `verifying`.
6. AFTER a dry run there SHALL be no verification; the incident ends `resolved` and says
   that nothing was changed.
7. `VERIFY_TIMEOUT_SECONDS` SHALL default to a value below the 240 seconds after which
   frozen-specter freezes again, so that its verification ends before that. (Since
   Phase 5 frozen-specter no longer freezes again after a restart; the default stays.)

### R4 — Cooldown

**User Story:** As an on-call engineer, I want Argus not to fix the same app again and
again, so that a fix that only buys a few minutes does not become a restart loop.

#### Acceptance Criteria

1. WHEN a fix was applied to a Deployment less than `FIX_COOLDOWN_MINUTES` ago, a new fix
   for the same Deployment SHALL wait for human approval, whatever its risk and
   confidence (property test).
2. THE incident SHALL say why it waits: the Deployment was fixed at a given time, and
   within the cooldown a human decides.
3. A dry run SHALL NOT start a cooldown.
4. `FIX_COOLDOWN_MINUTES=0` SHALL switch the cooldown off.

### R5 — A fix runs at most once

**User Story:** As an on-call engineer, I want each fix to run at most once, so that a
retried request or a restart of Argus can never apply it twice.

#### Acceptance Criteria

1. BEFORE each write, THE System SHALL record an intent for (incident, action) and
   SHALL refuse the write WHEN an intent for the same pair already exists (property
   test).
2. WHEN an intent was already completed, THE System SHALL reuse its recorded result and
   make no second write.
3. WHEN an intent was started but never completed (Argus stopped during the write), THE
   System SHALL NOT write again and SHALL end the incident `escalated`: the fix may or
   may not have been applied, and the reason says so.
4. AT startup, an incident left `fixing` or `verifying` SHALL end `failed` with a note
   that names, from its intents, which actions were applied.

### R6 — Audit trail

**User Story:** As the person responsible for the cluster, I want a complete record of
what Argus did and who decided, so that every change can be traced.

#### Acceptance Criteria

1. THE System SHALL record as incident events: every decision (with the approver's name,
   the time and the reason), the start and end of every action (with its result and
   snapshots), the start and end of the verification, and every notification sent or
   failed.
2. A decision SHALL require the approver's name: 1 to 80 printable characters, trimmed.
3. THE incident SHALL store who decided and when.
4. THE README SHALL say that the approver's name is a record and not an authentication.

### R7 — RBAC for Argus in a cluster

**User Story:** As a cluster administrator, I want Argus to have exactly the
permissions it needs and only in the namespaces I choose, so that it can never act
elsewhere.

#### Acceptance Criteria

1. A manifest SHALL define the ServiceAccount `argus-agent` in namespace `argus` and a
   ClusterRole `argus-agent` with: get, list and watch on pods, pods/log, events and
   replicasets; get, list, watch and patch on deployments; nothing else.
2. THE manifest SHALL contain no ClusterRoleBinding. Access SHALL be granted per
   namespace with a RoleBinding to the ClusterRole.
3. ON the kind cluster, THE permissions SHALL be checked with `kubectl auth can-i`: allowed
   in a namespace with the RoleBinding, denied in one without; delete denied everywhere;
   secrets denied everywhere.

### R8 — Notifications

**User Story:** As an on-call engineer, I want to be told when an incident needs me, so
that I do not have to watch the dashboard.

#### Acceptance Criteria

1. WHEN an incident starts to wait for approval, is escalated, fails, is resolved or is
   rejected, THE System SHALL send a message to `NOTIFY_SLACK_WEBHOOK_URL` (a Slack
   incoming webhook), to `NOTIFY_WEBHOOK_URL` (generic JSON) and to Telegram (R12), for
   each that is set. (Until R12, only the first three statuses were sent.)
2. THE message SHALL contain the app, the namespace, the status, the root cause, the
   risk and a link to the incident page under `PUBLIC_BASE_URL`; it SHALL contain no
   log, no event message and nothing `redact_secrets` would change.
3. A notification that fails or is slow SHALL never delay, block or fail the incident.
4. THE webhook addresses and the Telegram bot token SHALL be secrets: never logged,
   shown or stored.
5. Tests SHALL use mocked HTTP only.

### R9 — Access code

**User Story:** As the owner of a public demo or of a cluster with live fixes, I want
only people with the code to be able to approve fixes or start investigations.

#### Acceptance Criteria

1. WHEN `DRY_RUN=false` or `DEMO_MODE=true`, THE application SHALL refuse to start
   without an `ACCESS_CODE` of at least 12 characters.
2. IN those modes, a request to record a decision or to start an investigation by hand
   SHALL be refused with 401 unless it carries the access code; the comparison SHALL take
   the same time for any wrong code.
3. THE 401 answer SHALL not say whether the code was missing or wrong.
4. WHEN `DEMO_MODE=true`, THE application SHALL also refuse to start without a
   `WEBHOOK_TOKEN`: a public demo must not accept alerts from anyone.
5. `GET /api/v1/health` SHALL say whether the access code is required, and nothing about
   the code itself.
6. THE dashboard SHALL let a person enter the code once per browser session and send it
   with decisions and manual investigations.

### R10 — Settings

**User Story:** As a developer, I want every new value to be a documented setting with a
safe default, so that the app runs unchanged without configuration.

#### Acceptance Criteria

1. `VERIFY_TIMEOUT_SECONDS`: default 120, 30 to 600.
2. `VERIFY_STABLE_SECONDS`: default 20, 0 to 120, below `VERIFY_TIMEOUT_SECONDS`.
3. `FIX_COOLDOWN_MINUTES`: default 30, 0 to 1440.
4. `ACCESS_CODE` (secret), `DEMO_MODE` (default false).
5. `NOTIFY_SLACK_WEBHOOK_URL` and `NOTIFY_WEBHOOK_URL` (secrets, empty by default, https
   only, the Slack one on `hooks.slack.com`), `PUBLIC_BASE_URL` (default
   `http://localhost:5173`).
6. EVERY new setting SHALL be listed in `backend/.env.example` and in the README.
7. `TELEGRAM_BOT_TOKEN` (secret), `TELEGRAM_CHAT_ID` and `TELEGRAM_APPROVER_IDS`, empty
   by default. The chat id is required with the token; ids are whole numbers.

### R11 — What a human sees

**User Story:** As an on-call engineer, I want the dashboard to show the fix as it
happens and what it changed.

#### Acceptance Criteria

1. THE plain dashboard SHALL show the statuses `fixing` and `verifying`.
2. THE case file SHALL show each action with its result and the fields it changed, and
   the verification with its outcome.
3. THE approval dialog SHALL ask for the approver's name, and for the access code when it
   is required and not yet entered.
4. THE haunted versions of these states are Kiro's, in Phase 5.

### R12 — A conversation in Telegram or Slack

**User Story:** As the owner of the cluster, I want Argus to tell me in Telegram or
Slack, in plain words, what happened and what it did, and to ask me there before a
major fix, so that I can look after the cluster from my phone.

#### Acceptance Criteria

1. WHEN Argus applied a fix by itself and saw the app healthy afterwards, THE message
   SHALL say what happened, what Argus changed (each changed value, before and after)
   and for how long the app was seen healthy.
2. WHEN a fix waits for approval, THE message SHALL say what happened, what Argus wants
   to change (with the current and the new value where the evidence has them), and
   every reason why it asks instead of acting.
3. WHEN an incident is escalated or fails, THE message SHALL say what happened, what
   Argus did or tried, and why it stops, and that nothing more changes without a human.
4. WHEN a human rejected a fix, or the run that follows an approval ends, THE message
   SHALL say who decided and what came of it; in Telegram it SHALL be a reply to the
   first message about the incident.
5. A dry run SHALL say what would have been changed and that nothing was.
6. WHEN `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` are set, THE System SHALL send every
   message to that chat; a message that waits for approval SHALL carry the buttons
   Approve and Reject whenever a Telegram approver can exist for that chat.
7. A press SHALL be accepted only from a Telegram approver, in the chat
   `TELEGRAM_CHAT_ID`. Any other press SHALL change nothing and be answered so.
8. A decision made in Telegram SHALL be recorded exactly as one made with
   `POST /decision`: only an incident in `awaiting_approval` accepts it, at most once,
   with the approver's Telegram name. A later press SHALL change nothing and be
   answered with the decision already recorded.
9. THE Telegram API addresses contain the bot token, so they SHALL never appear in a
   log line or an error message.
10. Messages and the wait for presses SHALL never delay, block or fail an incident; the
    wait for presses SHALL retry after network errors, and stop when Telegram rejects
    the token.
11. Tests SHALL use mocked HTTP only.
