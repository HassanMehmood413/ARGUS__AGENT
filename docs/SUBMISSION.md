# Argus submission text

## Project name and category

**Argus Agent**. Category: **Costume Contest**.

**Tagline:** A night watch for Kubernetes: fixes what is safe, asks before risk,
and proves the app recovered.

## Inspiration

A small platform team can lose its night to an incident with a familiar cause:
a container outgrows its memory limit, a release cannot pull its image, or a process
stops answering without crashing. The hard part is not issuing a command. It is
collecting the right evidence, deciding whether a change is safe, and checking that
the change actually helped.

We wanted an on-call colleague that can take the first look while keeping the
engineer in control of consequential changes.

## What it does

Argus watches Kubernetes workloads and follows five steps: Detect, Investigate,
Approve, Fix, Verify. It gathers pod states, events, logs, deployment revisions and
optional metrics. A model can explain the cause and propose a fix; built-in rules
work without an API key and provide a fallback if the model is unavailable.

Its four actions are a rolling restart, rollback, scale-up and memory-limit increase.
The code checks the target and bounds, assigns risk itself and requires human approval
for medium or high risk. Every action is claimed before execution so it is not
applied twice. A late approval cannot change a Deployment whose revision has moved.
Argus verifies recovery and keeps the evidence, decision, changes and report together.
When an application's own code keeps crashing, it escalates instead of pretending a
restart is a fix.

The dashboard is a haunted graveyard with a purpose. Every app is a grave, the owl
watches an investigation, a glowing seal asks for approval, and a relit candle marks
a verified fix. Icons and plain labels keep it readable without relying on color.
Telegram supports approval buttons and incident threads; Slack receives the request
and result with a link to the dashboard.

A Connect section at the end of the landing page creates one installation file on
the user's device, with OpenAI, OpenRouter, Claude, Gemini, Grok or built-in rules
and one optional notification channel. A four-step guide helps each business
install its own dashboard; namespace, Deployment and pod identify each app. Its keys never
go through our server. Dry run is the default, and Prometheus is optional.

## How we built it

The backend uses Python, FastAPI, LangGraph and SQLite. Kubernetes access and model
providers have explicit interfaces; recorded responses make tests reproducible
without network calls. React and TypeScript render live incident events. One
non-root container serves the dashboard and API, with a persistent database volume.

Kiro generated the foundation and monitoring specifications and implemented the
first ten foundation tasks. Steering turned safety and design choices into shared
project rules. Hooks define the development gates, and property tests check their
invariants. Later phases and onboarding follow reviewed specifications and include
regression tests and real-cluster checks. The concrete examples and authorship are in
[the Kiro write-up](KIRO.md), with the original artifacts under `.kiro/`.

## Challenges and lessons

A passing suite once hid a broken approval flow because its tests never paused the
graph. Generated secret strings exposed redaction failures that examples missed.
Real-cluster trials caught stale alerts and approvals against an outdated release.
Each finding became a regression test or an explicit guard.

The newest install trial uses a fresh cluster with no monitoring stack: Argus detects
the problems itself, a dry run changes nothing, a new live approval raises a memory
limit from 64Mi to 128Mi, and a hung process recovers automatically. Both live fixes
were healthy and stable about 25 seconds after their patches. These are local-cluster
measurements, not a production SLA or a claim of customer adoption.

## What comes next

Pilot with a small platform team, measure escalation quality and false positives,
and add new actions only when they can meet the same approval and verification rules.

## Required publishing fields

- Link to the [public GitHub repository](https://github.com/devtayyabsajjad/Argus-Agent).
  Verify the full-history secret scan before switching the repository to public.
- Include the Vercel landing page, the
  [Memos test build instructions](../examples/memos/README.md#judge-test-build),
  and the public YouTube recording. The judge walkthrough generates an access code
  per installation and uses built-in rules, dashboard-only notifications and dry run.
- Publish `v0.1.0` with the version-tag workflow, set the GHCR package to public, and
  verify that a fresh cluster can pull the default installer image without registry
  credentials. Verify the landing page, repository and test guide in a signed-out browser.

The entry also needs the owner's eligibility confirmation and team details. Claim
student, startup, previous-participant or Crew bonuses only with the required proof.
Social and blog bonuses need their own qualifying public posts and URLs.

The [official rules](https://kiroween.devpost.com/rules) require submission by
**December 4, 2026 at 22:00 UTC**, which is **December 5 at 01:00 in Riyadh**.
Keep judge access working through **January 29, 2027 at 21:00 UTC**.
