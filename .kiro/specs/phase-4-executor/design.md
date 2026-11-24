# Design Document

## Overview

Phase 4 completes the pipeline (Detect, Investigate, Approve, **Fix, Verify**). The
graph gains one node, `verify`, after `apply_fix`, and `apply_fix` stops being a dry run
when `DRY_RUN=false`:

```
collect_evidence ─► analyze ─► propose_fix ─┬─ nothing to do ───────────────────────┐
                                           ├─ auto (low risk, sure, no cooldown) ─┐ │
                                           └─ needs a human ─► await_approval ─┐  │ │
                                                                approved ──────┴► apply_fix
                                                                rejected ─────────────┐  │
                                                                                      │  ▼
                                                                                      │ verify
                                                                                      ▼  ▼
                                                                                    summarize
```

What is new for the rest of the system: the statuses `fixing` and `verifying`, the
record of every action with snapshots before and after, the verification result, the
approver's name, a table of intents, the cooldown, notifications, and the access code.

`DRY_RUN` still defaults to true. In a dry run nothing below `execute_action` changes:
no cluster call, no intent, no verification, no cooldown.

## Architecture

### The write path

One fix, from approval to the cluster:

```
apply_fix                       (node)
  ├─ approval re-check          may_auto_apply(..., source, held_back) or a human decision
  └─ per action:
       claim_intent             (app/actions/intents.py)  new? already applied? started?
       execute_action           (app/actions/registry.py)
         ├─ allowlist, namespace guard            (Phase 1)
         ├─ DRY_RUN=true → dry-run record, no cluster call
         ├─ before = client.read_snapshot(...)    live state, read now
         ├─ check_bounds(action, params, before)  refuse what is out of bounds now
         └─ after  = client.<write>(...)          the patch; returns the cluster's answer
       complete_intent          applied / refused / failed, with the record
```

| Rule | Enforced in | Why there |
|---|---|---|
| Allowlist, registry risk, own Deployment | `propose_fix`, `guardrails`, `execute_action` (Phases 1 to 3) | unchanged |
| No write in a dry run | `execute_action` returns first; the client's DryRunError is the backstop | two layers, as before |
| Bounds against the live state | `check_bounds` in `app/actions/bounds.py`, called by `execute_action` | the evidence can be minutes old; the write uses what is true now |
| At most one write per (incident, action) | `claim_intent` before the write | survives a resumed graph and a restart of Argus |
| No automatic fix in the cooldown | `may_auto_apply(..., held_back=True)` | the single place that decides about automatic approval |
| Only patches, only listed fields | the four write methods of `RealKubernetesClient` | nothing else can write |

### Writes in the client

The write methods of `KubernetesClient` become final template methods, like the reads:
namespace guard, then the `DRY_RUN` backstop (`DryRunError`), then the implementation's
`_`-prefixed method. A new read, `read_snapshot(name, namespace)`, returns a
`DeploymentSnapshot` or None.

| Action | Patch (`RealKubernetesClient`) | Content type |
|---|---|---|
| `restart_deployment` | `spec.template.metadata.annotations["kubectl.kubernetes.io/restartedAt"]` = now, RFC 3339 | strategic merge |
| `rollback_deployment(revision)` | `replace /spec/template` with the template of the ReplicaSet of that revision, its `pod-template-hash` label removed | JSON patch |
| `scale_deployment(replicas)` | `spec.replicas` | strategic merge |
| `set_memory_limit(container, limit)` | `spec.template.spec.containers[name=container].resources.limits.memory`; the request is not touched (the bounds only allow a limit above the current one, which is at least the request) | strategic merge |

- **The content type is always set explicitly.** In the installed client (37.0.3),
  `patch_namespaced_deployment` picks `application/json-patch+json` for any body unless
  `_content_type` is given, so a dictionary patch would be sent as a JSON patch and
  rejected. A test checks the header of every write.
- Every write passes `field_manager="argus-agent"` and `field_validation="Strict"`
  (an unknown field is an error, never silently dropped).
- The response of the patch is the snapshot after.
- `rollback_deployment` takes the revision explicitly; `check_bounds` resolves "the
  previous revision" to a number first.
- A write that gets no answer (a timeout, a lost connection) raises
  `WriteOutcomeUnknownError`; the record is `uncertain` and the write is never sent
  again.
- `FakeKubernetesClient` cannot be written (`ReadOnlyClusterError`): the built-in data
  is fixed, and `DRY_RUN=false` requires `KUBERNETES_MODE=real` (checked at startup).

### Bounds against the live state

`check_bounds(action, params, before, revisions, settings)` repeats the guardrails'
bounds on the snapshot read just before the write, returns the parameters to write
with (for a rollback without a revision, the revision it returns to), and raises
`ActionRefusedError(reason)`:

| Action | Refused when, against the live Deployment |
|---|---|
| `set_memory_limit` | the container does not exist; its current limit is unknown; the new limit is not above it, above twice it, or above `MAX_MEMORY_LIMIT` |
| `scale_deployment` | the new count is not above the current one, above twice it, or outside `MIN_REPLICAS..MAX_REPLICAS` |
| `rollback_deployment` | no earlier revision exists; a named revision is not an earlier one |
| `restart_deployment` | never refused here (the guardrails already refused a crash loop and a pod that is ready) |

A refusal is not a failure of Argus: the Deployment changed since the evidence was
taken. The incident ends `escalated` with the reason.

**A Deployment that changed since the diagnosis.** An approval can come hours later.
Before the bounds, `execute_action(..., diagnosed_revision)` compares the live
Deployment's revision with the one in the evidence; when they differ (somebody
deployed, restarted or rolled it back in between), the action is refused and nothing
is written. `apply_fix` passes the evidence's revision for the first action of a fix
only: the cluster's answer to Argus's own first write still carries the old revision
number, so a second action of the same fix is not checked against it. An unknown
revision (none in the evidence, or none on the live Deployment) is not checked.
Without this rule a late rollback "to the previous revision" would return to the
broken release that a person had just replaced.

### Intents

Table `action_intent`: `id`, `incident_id`, `action`, `namespace`, `deployment_name`,
`params` (JSON), `status` (`started`, `applied`, `refused`, `failed`, `uncertain`),
`record` (JSON of the ActionRecord), `created_at`, `finished_at`, and a unique
constraint on (`incident_id`, `action`).

- `claim_intent(incident_id, action, params)` inserts a `started` row. If the insert
  hits the unique constraint, it returns the existing row instead, and `apply_fix`
  does not write:
  - existing `applied`: its record is reused; the fix counts as applied;
  - existing `started`: Argus stopped during the write; the record is `uncertain` and
    the incident ends `escalated`, "the change may or may not have been made";
  - existing `refused`, `failed` or `uncertain`: not retried.
- `complete_intent(id, record)` after the write; the intent takes the record's status.
- An exception from `execute_action` leaves the intent `started`: whether the write
  was sent is then unknown, so it is never repeated.
- A dry run claims nothing.
- Database work runs in a worker thread (`asyncio.to_thread`), as everywhere in a run.

### Verification

The `verify` node runs after `apply_fix`. When no write was applied (a dry run, a
refusal, a failure) it returns at once. Otherwise it polls every 5 seconds until
`VERIFY_TIMEOUT_SECONDS`:

1. Rollout complete: `observedGeneration >= generation`, and updated, ready and
   available replicas all equal the desired count.
2. Every pod of the Deployment's current revision (the ReplicaSet with the highest
   revision) is running and ready.
3. Stable: 1 and 2 held without a break for `VERIFY_STABLE_SECONDS`, and no container
   of those pods restarted during that time.

Each poll compares the restart count of every current pod with the start of the
window: a restart, or a pod replaced by another, starts the window again. A poll
never sleeps past the timeout. Healthy → `resolved`. Time up → `escalated`: "The fix
was applied, but the app did not recover within N seconds", with what the last poll
saw (for example "1 of 1 replicas
updated, 0 ready; pod memory-zombie-...: CrashLoopBackOff, 3 restarts"). A read that
fails during verification counts as "not yet healthy"; the error is noted.

The stability window matters for memory-zombie: a pod that is OOM-killed is briefly
"running" before it is killed again.

`VERIFY_TIMEOUT_SECONDS` defaults to 120, below the 240 seconds after which
frozen-specter froze again at the time (since Phase 5 a restart heals it for good);
with 5 seconds between polls and a 20-second window, a healthy app is confirmed in
about 30 seconds.

### Statuses while fixing

The runner streams the graph with `stream_mode=["updates", "tasks"]` (LangGraph 1.2):
a task-start event for `apply_fix` sets `fixing`; one for `verify`, when a write was
applied, sets `verifying`. The rest is unchanged: the database is updated before the
event that announces it.

| Status | Meaning | Open? |
|---|---|---|
| `fixing` | the fix is being applied | yes |
| `verifying` | the fix was applied; Argus is watching the app | yes |

At startup, an incident still `fixing` or `verifying` ends `failed`, with a note built
from its intents: which actions were applied, which may or may not have been, which
were not made, and that the verification did not finish. (The same note closes an
interrupted `pending` or `investigating` incident since P4-T05; an incident with no
intent had nothing written, because an action is claimed before it is written.)

### Cooldown

`propose_fix` asks `last_applied_fix(namespace, deployment, since, other_than)`: the
newest intent with status `applied` for the same Deployment, of another incident,
finished within `FIX_COOLDOWN_MINUTES`. If there is one, the state gets
`held_back = {"fixed_at", "incident_id", "action", "until", "minutes", "note"}`, and
`may_auto_apply(..., held_back=True)` returns False. The incident stores it
(`Incident.held_back`), the API returns it, and the approval dialog shows the note. The report and the case file say:
"Not applied automatically: frozen-specter was fixed at 10:42 (incident ...); within
30 minutes of a fix a human decides."

A dry run writes no intent, so it starts no cooldown; it also reads no history,
because nothing it routes is written.

### A pod Argus cannot see

Found in the exit check on the kind cluster: Alertmanager delivered an alert about a
frozen-specter pod deleted a moment before, while the Deployment's new pod did not
exist yet. The evidence had no pod, only the old pod's readiness events and "0 of 1
replicas ready"; the model diagnosed a hung app with confidence 0.8, and the restart
was applied automatically to an app that was only starting.

So `propose_fix` also holds a fix back when the evidence has no pod:
`held_back = {"reason": "pod_not_found", "note": ...}`. The cooldown's `held_back`
carries `"reason": "cooldown"`; when both apply, the cooldown is the reason given. The
rule holds in a dry run too, so a dry run routes exactly as a live run would.

### A restart for a pod that is ready

Found in the same exit check, after the fix above: an alert about a memory-zombie pod
replaced a moment before. Its evidence was the Deployment's current pod, running,
ready and never restarted; the model still called the app "not responding" (confidence
0.8) and proposed a restart, which only the cooldown kept from being applied.

Two changes:

- The guardrails drop `restart_deployment` when the evidence's pod is ready
  (`app/agents/guardrails.py`, `_restart`). A pod that answers its readiness probe does
  not show a hung app, whatever the model says. With nothing left, the incident is
  `escalated` with the reason: "Pod ... is running and ready: it answers its
  readiness probe, so the evidence does not show a hung app, and a restart cannot be
  justified by it."
- When the alert names a pod that no longer exists and the evidence is about another
  pod of the same Deployment, the evidence carries a warning that says so
  (`build_evidence`): "The pod in the alert (...) no longer exists; this evidence is
  about ..., a current pod of the same Deployment. The alert may describe a state that
  is already over." The model and the case file both see it.

### An alert that is already over

Found in the live run with Telegram: a minute after memory-zombie's approved fix,
Alertmanager delivered an alert about the pod the fix had replaced. The model called
the app healthy and still proposed a fix; the guardrails dropped it as contradictory
and the incident went to a human ("needs a human") for an app that was fine.

`alert_already_over` (`app/agents/patterns.py`), called by `analyze` before the model,
closes such an alert from the evidence alone when all of this holds: the alert names a
pod, and that pod no longer exists; the current pod is running and ready, has never
restarted and has no warning events; the Deployment's rollout is complete with every
replica ready. The diagnosis is then `healthy` (`source: rules`), the model is not
asked, and the incident is `resolved` with "Nothing needed fixing". If the problem
comes back, its next alert names the current pod and is diagnosed as usual, so the
rule can delay a fix by one alert at most, never hide one. An alert about the current
pod itself is unaffected: a ready pod is still never restarted (the section above).

### Audit trail

| Event | Payload | When |
|---|---|---|
| `decision_recorded` | `decision`, `approver`, `reason`, `decided_at` | a human decided (first event of the resumed run) |
| `fix_started` | `actions` (names) | `apply_fix` starts |
| `action_finished` | the ActionRecord: `name`, `params`, `status`, `message`, `changes`, `started_at`, `finished_at` | after each action |
| `fix_applied` | `results` (as before) | `apply_fix` ends |
| `verification_started` | `timeout_seconds` | `verify` starts and something was applied |
| `verification_finished` | `outcome`, `seconds`, `detail` | `verify` ends |
| `notification_sent` / `notification_failed` | `channel` (`slack`, `webhook`, `telegram`), `kind` on failure, `message_id` for Telegram | after each notification |
| `decision_recorded` | as above, the approver being "<name> (Telegram)" | a press in Telegram was accepted |

`POST /decision` requires `approver` (1 to 80 printable characters, trimmed). The
incident stores `decided_by` and `decided_at`.

### Notifications

`app/integrations/notify.py`: `Notifier(settings, transport=None)`, built once with the
other clients (`Clients.notifier`). The runner calls it after the incident is stored as
`awaiting_approval`, `escalated` or `failed`, with a hard limit of 5 seconds; the
notifier never raises.

| Channel | Body |
|---|---|
| Slack (`NOTIFY_SLACK_WEBHOOK_URL`) | `{"text": "..."}`: status in words, app and namespace, root cause, risk, link |
| Generic (`NOTIFY_WEBHOOK_URL`) | `{"incident_id", "status", "deployment", "namespace", "severity", "risk", "root_cause", "url"}` |

The root cause is cut to 300 characters and passed through `redact_secrets`; no log line
or event message is ever included. The link is `PUBLIC_BASE_URL/incidents/<id>`. Slack's
control characters `&`, `<` and `>` are escaped. Failures are recorded by class only
(`HTTP 500`, `ConnectError`, `TimeoutError`), never with the URL, which is a secret. A
redirect is not followed: it counts as a failure. The runner notifies after a run ends
or pauses, so the message always describes the incident as it is stored.

With R12 the runner also notifies on `resolved` and `rejected`, and every channel
carries the same message in plain words (next section).

### A conversation in the chat

Added after the first exit check, at the owner's request (R12).

**The message.** `app/integrations/messages.py` turns a stored incident into a
`Message`: a headline, a few short lines, whether it asks for a decision, and whether
it follows up an earlier message. It reads only the incident row (diagnosis, evidence,
action records, verification, `held_back`, decision); it never reads logs or event
messages, and every text taken from the model, the cluster or a person goes through
`safe_text` (redacted, one line, cut, redacted again). Each channel only formats it,
and passes what it sends through `redact_secrets` once more as its very last step:
Property 6 found that two safe texts side by side can read like a secret (a person
called "Authorization:" followed by Argus's "rejected the fix").

| Incident | Headline | Lines |
|---|---|---|
| resolved, applied by itself | ✅ frozen-specter is healthy again | What happened; What I did (each change, before → after); Result: healthy and stable N s after the fix |
| awaiting approval | 🟡 memory-zombie needs your OK | What happened; What I want to do (current → new value); Why I ask (every reason) |
| resolved after an approval | ✅ memory-zombie is healthy again | What I did, "as approved by Ada"; Result (a follow-up) |
| rejected | 👍 Left memory-zombie as it is | Ada rejected the fix (and the reason); nothing was changed (a follow-up) |
| escalated, nothing done | 🔴 crash-wraith needs a human | What happened; Why I am not fixing it; I changed nothing |
| escalated after a fix | 🔴 memory-zombie did not recover | What happened; What I did or tried; Result; nothing more changes without a human |
| failed | ⚠️ The fix for memory-zombie failed | What happened; What I tried and what the cluster answered, or that the run stopped with an error |
| resolved, healthy | ✅ healthy-ghost looks healthy | What I found; nothing needed fixing |
| resolved, dry run | 🧪 Dry run for frozen-specter | What happened; What I would have done; nothing was changed (DRY_RUN=true) |

**Why it asks.** `approval_reasons(...)` in `app/actions/registry.py` returns every
reason a fix waits for a human (held back, fallback diagnosis, an action that is not
allowlisted, a risk that is not automatic, a confidence below the threshold), in words.
`may_auto_apply` is now `not approval_reasons(...)`, so the message can never give a
reason the router did not use. A cooldown or unseen-pod hold is told with its own note.

**Channels.**

| Channel | Format |
|---|---|
| Telegram | `sendMessage` with `parse_mode=HTML`: the headline in bold, every text escaped (`&`, `<`, `>`); the link as plain text; buttons as an inline keyboard whose `callback_data` is `approve:<id>` or `reject:<id>` |
| Slack | `{"text": ...}`: the headline in bold (`*...*`), the lines, and "Approve or reject it in the case file" with the link; Slack buttons need a public HTTPS endpoint, so they wait for the hosted deploy |
| Generic | the fields of R8 plus `headline` and `text` (the message as plain text) |

**Threads.** A Telegram message's `message_id` is stored in its `notification_sent`
event. A later message about the same incident is sent as a reply to the first one
(`reply_parameters`, with `allow_sending_without_reply`, so a deleted message never
loses the reply).

**Presses.** `app/api/telegram.py` runs while the application runs, when the token and
the chat are set: it asks Telegram for presses with long polling (`getUpdates`,
`allowed_updates=["callback_query"]`, 25 s), so no public address is needed. For each
press it checks, in this order: the chat is `TELEGRAM_CHAT_ID` and the data is
`approve:` or `reject:` and a UUID; the person is a Telegram approver. Then it records
the decision with `claim_decision` (`app/api/decisions.py`), the same atomic claim
`POST /decision` uses, and resumes the run with `resume_agent`. It answers every press
(Telegram shows the answer to the person who pressed). The approver is recorded as
"<first and last name, or @username> (Telegram)".

The resumed run, wherever the decision was made (Telegram or the dashboard), removes
the request's buttons and, for an approval, replies in the thread at once: "✅ Approved
by Ada. Applying the fix now; I will report back here." (applying and verifying a fix
can take two minutes). A rejection gets no reply of its own: the message that ends its
run says who rejected it, a moment later.

| Press | Answer | Change |
|---|---|---|
| By an approver, incident awaiting approval | "Approved. Applying the fix now." / "Rejected." | decision recorded, run resumed (buttons removed, reply) |
| By an approver, already decided | "Already approved by Ada at 09:31 UTC." | buttons removed |
| By an approver, no such incident | "This incident no longer exists." | buttons removed |
| By anyone else | "Only an approver can decide this." | none |
| From another chat, or data that is not Argus's | "This button is not for this chat." | none |

The wait for presses is started with the application only when someone may press
(`approvals_possible`); it reads each update once (`offset`), ignores anything but a
press, and one press that fails to be handled never stops the others.

Why Telegram decisions do not use the access code: the code guards the HTTP API,
which anyone can reach. A press reaches Argus only through the bot's own
`getUpdates`, authenticated by the token, and carries the Telegram user who pressed;
only listed approvers count. Human approval for every major fix is unchanged.

**The token.** It is part of every API address
(`https://api.telegram.org/bot<token>/<method>`), so `app/integrations/hidden_urls.py`
(the log filter the notifier's webhook URLs already used, moved to a module of its
own) hides every address under that prefix, in a record's arguments and in its
message; every `TelegramBot` registers its prefix when it is built. Failures are a
`TelegramError` with the kind only, raised without the original exception, so no
traceback can show the address. Telegram's own error text (`description`) is never
logged; only the status code is.

**Errors.** A network error or a 5xx waits 1, 2, 4 ... up to 60 s and tries again.
401 or 404 (the token is wrong) stops the wait for presses with one warning; messages
are still attempted and fail by kind. 409 (another process reads the bot's updates, or
a webhook is set) is logged once and retried after 30 s. One application process per
bot: SQLite and the in-process runs already require it.

**Setup.** `make telegram-check` (`backend/scripts/telegram_check.py`) reads the token
in-process and says which bot it is. Without `TELEGRAM_CHAT_ID` it waits up to a minute
for a message to the bot and lists the chats that wrote (id, kind, name), marking
nothing as read; with it, it sends a test message and says who can approve there. It
never prints the token, not even when the settings refuse it (it prints the field and
the reason, never pydantic's text, which repeats the input). It is run while Argus is
stopped, because one reader per bot.

### Access code

`require_access_code` is a dependency of `POST /api/v1/incidents` and
`POST /api/v1/incidents/{id}/decision` (and of the chaos endpoints of Phase 5). When
`DRY_RUN=false` or `DEMO_MODE=true` it compares the header `X-Access-Code` with
`ACCESS_CODE` using `secrets.compare_digest` on bytes; a missing or wrong code gets 401
with the same body. Otherwise it does nothing.

Startup checks (`validate_safety_settings`, next to `validate_llm_settings`):

- `DRY_RUN=false` requires `KUBERNETES_MODE=real`.
- `DRY_RUN=false` or `DEMO_MODE=true` requires an `ACCESS_CODE` of at least 12
  characters.
- `DEMO_MODE=true` requires `WEBHOOK_TOKEN`.
- `DRY_RUN=false` without `WEBHOOK_TOKEN` is allowed on a developer machine, with a
  warning in the log.

The dashboard keeps the code for the browser session (`sessionStorage`), asks for it
when `GET /api/v1/health` says it is required, and sends it with decisions and manual
investigations.

### RBAC

`deploy/argus-rbac.yaml`: namespace `argus`, ServiceAccount `argus-agent`, ClusterRole
`argus-agent` (pods, pods/log, events, replicasets: get, list, watch; deployments: get,
list, watch, patch), and no ClusterRoleBinding. `cluster/rbac/rolebinding-crypt.yaml`
grants it in `crypt` for the local cluster. `make rbac-check` applies both to the kind
cluster and checks with `kubectl auth can-i --as=system:serviceaccount:argus:argus-agent`.
P6-T03 folds the manifest into `install.yaml`.

## Components and Interfaces

| Component | File | Responsibility |
|---|---|---|
| `read_snapshot`, the four writes | `app/integrations/kubernetes.py` (final), `kubernetes_real.py` (patches) | Read the live Deployment; patch it |
| `DeploymentSnapshot`, `snapshot_changes` | `app/integrations/kubernetes.py` | What a fix can change; the difference between two snapshots |
| `check_bounds`, `ActionRefusedError` | `app/actions/bounds.py` | Bounds against the live state |
| `execute_action` | `app/actions/registry.py` | Dry run or live write, returns an `ActionRecord` |
| `claim_intent`, `complete_intent`, `last_applied_fix`, `intents_of` | `app/actions/intents.py` | At most once; cooldown |
| `apply_fix` | `app/agents/nodes/apply_fix.py` | Approval re-check, intents, records |
| `verify` | `app/agents/nodes/verify.py` | Watch the app until healthy or time up |
| `propose_fix` | `app/agents/nodes/propose_fix.py` | Adds `held_back` |
| `may_auto_apply` | `app/actions/registry.py` | Gains `held_back` |
| `summarize` | `app/agents/nodes/summarize.py` | Final status from the fix and the verification; report sections |
| `Notifier` | `app/integrations/notify.py` | Slack, generic webhook and Telegram |
| `compose`, `Message` | `app/integrations/messages.py` | An incident in plain words |
| `approval_reasons` | `app/actions/registry.py` | Why a fix waits for a human; `may_auto_apply` uses it |
| `TelegramBot` | `app/integrations/telegram.py` | The Bot API calls Argus makes |
| `TelegramApprovals`, `claim_decision` | `app/api/telegram.py`, `app/api/decisions.py` | Presses in Telegram; the decision claim shared with `POST /decision` |
| `require_access_code`, `validate_safety_settings` | `app/api/deps.py`, `app/config.py` | Access code; startup checks |
| Runner | `app/api/agent.py` | `fixing`, `verifying`, new events, notifications |
| RBAC | `deploy/argus-rbac.yaml`, `cluster/rbac/` | Permissions in a cluster |

### What changes in the modules that exist

| Existing code | Change |
|---|---|
| `KubernetesClient` write stubs raise NotImplementedError when DRY_RUN=false | Final template methods; the real client patches; the fake client refuses |
| `execute_action` returns `{"status", "message"}` | Returns an `ActionRecord` (as a dict); reads the live Deployment and checks bounds before writing |
| `apply_fix` sets `final_status="resolved"` | Sets `fix_outcome` and `action_results`; the final status comes from `verify` and `summarize` |
| `graph.py`: `apply_fix → summarize` | `apply_fix → verify → summarize` |
| `summarize` never reports `failed` | Reports `failed` when the cluster rejected a write; otherwise as before |
| `IncidentStatus` | Gains `fixing`, `verifying`; `OPEN_STATUSES` too |
| `Incident` | Gains `decided_by`, `decided_at`, `actions` (JSON), `verification` (JSON) (`SCHEMA_VERSION` 3), and `held_back` (JSON) (`SCHEMA_VERSION` 4) |
| `DecisionRequest` | Gains `approver` |
| `recover_interrupted_incidents` | Also closes `fixing` and `verifying`, naming the applied actions |
| `Clients` | Gains `notifier` |

## Data Models

```python
class DeploymentSnapshot(CamelModel):
    name: str
    namespace: str
    revision: int
    generation: int
    observed_generation: int
    replicas: int
    ready_replicas: int
    updated_replicas: int
    available_replicas: int
    restarted_at: str | None          # pod template annotation
    containers: list[ContainerSnapshot]  # the fields of ContainerEvidence, which extends it

class FieldChange(CamelModel):
    field: str                        # "replicas", "container app memory limit", ...
    before: str | None
    after: str | None

class ActionRecord(CamelModel):
    name: str
    params: dict[str, Any]
    status: Literal["dry_run", "applied", "refused", "failed", "uncertain"]
    message: str
    before: DeploymentSnapshot | None
    after: DeploymentSnapshot | None
    changes: list[FieldChange]
    started_at: str
    finished_at: str

class Verification(CamelModel):
    outcome: Literal["healthy", "not_recovered"]
    seconds: float
    detail: str                       # what the last poll saw, in words
```

`Incident` gains `decided_by`, `decided_at`, `actions` (JSON list of ActionRecord),
`verification` (JSON) and `held_back` (JSON). `AgentState` gains `fix_outcome`
(`dry_run`, `applied`, `refused`, `failed`, `uncertain`, or absent), `verification`,
`held_back` and `approver`. The schema version becomes 4 (3 with P4-T05, 4 with
P4-T04): an old database file is refused at startup with the message to run
`make db-reset`.

### Settings

| Setting | Type | Default | Rule |
|---|---|---|---|
| `VERIFY_TIMEOUT_SECONDS` | int | `120` | 30 to 600 |
| `VERIFY_STABLE_SECONDS` | int | `20` | 0 to 120, below the timeout |
| `FIX_COOLDOWN_MINUTES` | int | `30` | 0 to 1440; 0 switches it off |
| `ACCESS_CODE` | secret | empty | at least 12 characters when required |
| `DEMO_MODE` | bool | `false` | |
| `NOTIFY_SLACK_WEBHOOK_URL` | secret | empty | `https://hooks.slack.com/...` |
| `NOTIFY_WEBHOOK_URL` | secret | empty | `https://...`, or `http://` to localhost |
| `PUBLIC_BASE_URL` | str | `http://localhost:5173` | `http://` or `https://` |
| `TELEGRAM_BOT_TOKEN` | secret | empty | the token @BotFather gives; empty: no Telegram |
| `TELEGRAM_CHAT_ID` | str | empty | a whole number (negative for a group); required with the token |
| `TELEGRAM_APPROVER_IDS` | list of whole numbers | empty | empty: only the owner of a private chat |

## Correctness Properties

Each property is a Hypothesis test that generates the inputs.

### Property 1: A dry run never writes

For any incident, any proposed fix and any decision, with `DRY_RUN=true` no write
method of the Kubernetes API is called.

**Validates: Requirements 1.3**

### Property 2: A write stays inside its bounds

For any live Deployment and any action that reaches `execute_action`, a write is sent
only when the change is inside the bounds against that live Deployment, and the patch
touches only the fields of its action.

**Validates: Requirements 1.2, 1.4, 1.5**

### Property 3: A fix runs at most once

For any sequence of `apply_fix` runs for one incident (repeated, interleaved, after a
crash between claim and completion), each action is written at most once.

**Validates: Requirements 5.1, 5.2, 5.3**

### Property 4: The cooldown holds

For any history of applied fixes and any new fix, with `DRY_RUN=false`, a fix of a
Deployment that was fixed less than `FIX_COOLDOWN_MINUTES` ago is never routed to
`apply_fix` without a human.

**Validates: Requirements 4.1, 4.3**

### Property 5: Resolved means healthy

For any sequence of states the verification observes, the incident ends `resolved` only
when the rollout was complete and every current pod running and ready, without a break
and without a restart, for `VERIFY_STABLE_SECONDS`.

**Validates: Requirements 3.2, 3.3**

### Property 6: A notification cannot leak or block

For any incident text, the notification contains nothing `redact_secrets` would change,
is bounded in length, and the notifier never raises, whatever the endpoint answers.

**Validates: Requirements 8.2, 8.3**

### Property 7: No change without the code

For any header value, with the access code required, a decision or a manual
investigation is accepted only when the header equals `ACCESS_CODE`.

**Validates: Requirements 9.2**

### Property 8: A message gives the reasons the router used

For any proposed fix, confidence, source, hold and settings, `approval_reasons` is empty
exactly when `may_auto_apply` is true, and a message that asks lists them.

**Validates: Requirements 12.2**

### Property 9: Only an approver decides in Telegram

For any press (any chat, any person, any data, any incident status), a decision is
recorded only when the chat is `TELEGRAM_CHAT_ID`, the person is a Telegram approver,
the data names an incident awaiting approval, and no decision was recorded before.

**Validates: Requirements 12.7, 12.8**

### Property 10: A fix is written only to the revision it was made for

For any revision in the evidence and any live revision, a write is sent exactly when
the two are the same.

**Validates: Requirements 1.9**

## Error Handling

| Situation | Handling |
|---|---|
| The cluster rejects a write | Intent `failed`; incident `failed` with the cluster's reason; no retry |
| A write gets no answer | Record `uncertain`; incident `escalated`: the change may or may not have been made; no retry |
| The Deployment cannot be read before the write | Record `failed`; nothing written; incident `failed` |
| The live Deployment is out of bounds | Intent `refused`; incident `escalated` with the reason |
| The Deployment changed since the diagnosis | Intent `refused`; nothing written; incident `escalated` naming both revisions |
| The Deployment no longer exists | `refused`; `escalated` |
| An intent for the action exists | No write; reuse (`applied`), or `escalated` (`started`), or nothing (`refused`, `failed`) |
| A read fails during verification | Counts as "not yet healthy"; noted in the verification |
| The app does not recover in time | `escalated`, "the fix was applied, but the app did not recover within N seconds" |
| Argus stops during a fix | At startup: `failed`, naming the applied actions from the intents |
| A notification fails or is slow | Event `notification_failed` with the kind; the incident is unaffected |
| Missing or wrong access code | 401, same body for both |
| Telegram unreachable, or 5xx | Messages fail by kind; the wait for presses retries after 1 to 60 s |
| Telegram rejects the token (401, 404) | The wait for presses stops with one warning |
| Another reader of the bot (409) | One warning; retried after 30 s |
| A press by someone else, or a stale press | Answered; nothing recorded |
| Unsafe settings | The application does not start (`validate_safety_settings`) |

## Testing Strategy

| Test file | What it covers |
|---|---|
| `tests/test_kubernetes_writes.py` | The four patches on the recorded cluster: bodies, content types, field manager, snapshots; the fake refuses |
| `tests/test_bounds.py` | Every row of the bounds table; Property 2 |
| `tests/test_stale_fix.py` | A fix approved after the Deployment changed is refused, the late rollback it prevents, a two-action fix; Property 10 |
| `tests/test_intents.py` | Claim, complete, reuse, crash in between; Property 3 |
| `tests/test_verify.py` | Healthy, not recovered, stability window, read errors, timeout; Property 5 (time is simulated) |
| `tests/test_cooldown.py` | Held back within the window, not after it, not for dry runs; Property 4 |
| `tests/test_notify.py` | Slack and generic bodies, escaping, redaction, timeouts, errors; Property 6 |
| `tests/test_messages.py` | Every row of the message table, from stored incidents; Property 8 |
| `tests/test_telegram.py` | Bodies, buttons, threads, escaping, the token never logged, errors |
| `tests/test_telegram_approvals.py` | Presses through the whole application against a mocked Bot API; Property 9 |
| `tests/test_access_code.py` | Startup checks, 401s, health; Property 7 |
| `tests/test_phase4_integration.py` | The four victims with `DRY_RUN=false` through the whole application on the recorded cluster, whose fake API applies the patches and then reports the healed state; Property 1 |

Exit check on the kind cluster with `DRY_RUN=false` (tasks.md).
