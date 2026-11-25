# Design for cluster onboarding

## Overview

The watcher is another detection source for the existing pipeline:
Detect, Investigate, Approve, Fix, Verify. It has no additional action path or
permissions. Connect uses the light theme and generates a file in the browser.

## Architecture

```mermaid
flowchart LR
  Pods[Kubernetes pods] --> Watcher
  Alertmanager --> Open[Serialized incident opening]
  Watcher --> Open
  Open --> Graph[Existing agent graph]
  Graph --> Guards[Approval and action guards]
  Guards --> Verify[Apply once and verify]
  Connect[Client-only form] --> File[Local YAML download]
  File --> Install[kubectl with explicit context]
```

## Components and interfaces

- `app/watcher.py`: injected clock, classification, hold times, observation state,
  ReplicaSet fingerprints, handled-incident lookup and owned tasks.
- `app/api/webhooks.py`: `open_incidents` serializes coverage and creation with a
  process lock shared by both detectors. SQLite uses one process and replica;
  this is not distributed coordination.
- `app/main.py`: starts the watcher after recovery and closes it at shutdown.
- `src/lib/install.ts`: typed choices, validation, random codes and YAML generation.
  JSON-quoted strings are valid YAML double-quoted scalars.
- `src/components/landing/ConnectSection.tsx`: form, errors, download, masked code
  and a four-step manual guide before the final call to action and footer.
- `src/Root.tsx`: lazy landing route outside the incident provider; `/connect`
  redirects to `/#connect`.
- `app/integrations/llm.py`: provider-key/endpoint checks and the existing guarded
  structured-output transport, with compatible parameters for Anthropic, Gemini
  and xAI. Only Anthropic receives an optional workspace header.

## Data models

`IncidentSource.watcher` identifies detection in the case file. A `Report` holds an
alert, its ReplicaSet version, first observation time and whether it began during
this process's watch. The resulting incident persists in SQLite.

Install choices live in component state. Preparing a file snapshots them and creates
two independent 24-byte values encoded as 32 URL-safe characters. Editing discards
the prepared result. Credentials go only into `Secret.stringData`.

Notification selection is one radio group: dashboard only, Telegram or Slack.
Switching discards both sets of credentials before the new channel is configured.
The generator independently rejects simultaneous Telegram and Slack credentials.
Provider switching also clears the previous API key, model and workspace ID.
Every real provider uses the shared `LLM_PROVIDER=openai` transport, its own key,
and its own endpoint and model. Existing budgets, fallback and fix guards apply.

The manual guide accepts an explicit Kubernetes context and a local port. An
allowlist excludes shell punctuation from context names; ports are integers from
1024 to 65535. Invalid input hides dependent commands. Commands are displayed and
copied locally; the page never executes them or contacts the cluster. Each business
installs its own instance; case files associate evidence and actions with that
instance's namespace, Deployment and pod.

## Correctness properties

| Property | Requirements | Verification |
| --- | --- | --- |
| Concurrent detectors open once | R2.1 | Threaded regression in `test_watcher.py` |
| Simulated approval never grants live approval | R2.3, R2.5 | Dry/live regression and existing approval properties |
| Shutdown closes owned tasks | R2.4 | Cancellation regression |
| Download matches manifests and scoped RBAC | R3.4 | `install.test.ts`, for LF and CRLF |
| Values cannot inject YAML documents | R3.5 | Quoting regression |
| Choices leave neither API traffic nor storage | R3.1 | Component and browser checks |
| Only one notification channel is installed | R3.2 | Generator rejection and channel-switch component tests |
| Native keys reach only the intended endpoint | R3.7 | Generator validation, backend startup checks and actual SDK transport tests with a mock HTTP server |
| Guide commands use validated context and port | R3.8 | Component tests, including shell punctuation and occupied-port alternative |
| Connect precedes the final call to action and legacy links resolve | R4.4 | Landing and root-route regressions |

## Error handling

A failed namespace does not stop the loop; failed iterations retry next interval.
Invalid audit records do not qualify as simulations. New live runs never reuse
decisions. Validation blocks malformed choices. Missing crypto gives an error;
clipboard failure leaves selectable text. Image availability, existing namespaces
and a default storage class are explicit prerequisites.

## Testing strategy

Unit tests use recorded data and an injected clock, with no network. Run both full
gates and inspect production pages at three widths with both motion settings. Apply
a downloaded file to a fresh kind cluster without Prometheus: approve a dry run,
enable live fixes, verify fresh approval and an actual memory patch, then check
automatic recovery of the hung app and escalation of an app-caused crash loop.
