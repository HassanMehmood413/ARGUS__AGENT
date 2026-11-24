# Requirements Document

## Introduction

Phase 5 finishes the user interface before anything is hosted (the owner: "finish the
UI overall before moving to hosting ... no lag ... ready for production and usage").
The landing page is done (spec `phase-5-landing`). This spec covers the dashboard:
the graveyard, the case file of an incident, the setup and status page, and the chaos
panel of the public demo.

The owner chose the look: haunted, in the landing page's three colours turned to
night. Ink black, white, and one orange accent; the graveyard ideas (tombstones, the
owl's eyes on the app it is checking, fog) carry the theme; every state is an icon and
plain words. No sound effects and no 3D (the owner chose neither, to keep the pages
fast).

This spec was written by Claude Code, at the owner's request, in the layout Kiro uses.

## Glossary

- **App**: a Deployment in a watched namespace. The graveyard shows one grave per app.
- **Grave state**: what the graveyard says about an app, from its pods and its latest
  incident together (for example "Needs your approval", "Crash loop", "Healthy").
- **Case file**: the page of one incident.
- **Victim**: an app labelled `argus.dev/victim: "true"`, the only kind chaos may touch.
- **Chaos**: the demo tool that breaks a victim on purpose (steering `tech.md`, "Demo
  chaos tools"). It is never an agent action.

## Requirements

### R1: The graveyard

**User Story:** As an on-call engineer, I want to see every app and its state at a
glance, so that I know within five seconds whether anything needs me.

#### Acceptance Criteria

1. The dashboard SHALL show one grave per Deployment in each watched namespace, read
   from the cluster, and not one card per incident.
2. Each grave SHALL show the app's name, its grave state as an icon and plain words,
   one line of detail (what is wrong or what Argus wants to do), and a link to its
   latest case file when it has one.
3. The grave state SHALL combine the pods and the latest incident: an incident Argus
   is working on (investigating, waiting for approval, applying or checking a fix)
   decides first; then a broken pod (crash loop, out of memory, bad release, not
   responding, or otherwise unhealthy), shown as "Needs a human" while the latest
   incident was handed to a human; then a fix made in the last 15 minutes ("Fixed");
   otherwise "Healthy", or "Starting" while replicas are not yet ready.
4. A grave waiting for approval SHALL offer "Review fix" on the grave itself.
5. A summary SHALL say how many apps there are, how many need you and how many Argus
   is working on.
6. A legend of every grave state SHALL always be visible.
7. A namespace Argus cannot read (no RoleBinding) SHALL be named with the reason, not
   shown as an empty graveyard.
8. The most recent case files SHALL be listed under the graves, with a page that lists
   older ones.

### R2: The case file

**User Story:** As the person who approves fixes, I want one page that tells the whole
story of an incident, so that I can decide quickly and check what Argus did.

#### Acceptance Criteria

1. The case file SHALL show the root cause, a confidence meter with the threshold
   under which Argus never acts alone, who diagnosed (the model or the rules), the
   proposed actions with their risk, and why Argus waits or did not act.
2. It SHALL show the fix as it ran: each action with its result, the fields it changed
   (before and after), and the check of the app afterwards.
3. It SHALL show the timeline of the incident's events, with times, and the evidence
   (pod, Deployment, metrics, logs, Kubernetes events).
4. The approval dialog SHALL label its buttons "Seal the ritual" (approve the fix) and
   "Banish" (reject it), each with its plain meaning under it, and keep the approver's
   name and reason as today.

### R3: The Summoning Circle (setup and status)

**User Story:** As the person installing Argus, I want a page that tells me whether
everything is connected, so that I can fix the setup without reading logs.

#### Acceptance Criteria

1. The page SHALL show live checks of Kubernetes (each watched namespace separately),
   Prometheus and the model, and which notification channels are set up.
2. It SHALL show the run mode (dry run or live, demo or not) in plain words, the
   watched namespaces and their apps.
3. It SHALL offer the Alertmanager webhook snippet with a copy button. Where a token is
   needed the snippet shows a placeholder, never the value of `WEBHOOK_TOKEN`.
   Before it, it SHALL offer the alert rules for the watched namespaces (a
   PrometheusRule), also with a copy button; the snippet sends exactly those alerts
   to Argus and holds back the general ones of a container a specific one describes.
4. The checks SHALL be cheap: no call to the model (it costs money), and the results
   are cached for a few seconds so many open pages do not load the cluster.

### R4: Summon chaos (the demo)

**User Story:** As a judge trying the public demo, I want to break an app myself, so
that I can watch Argus find the cause, ask me and fix it.

#### Acceptance Criteria

1. The chaos panel SHALL exist only when `DEMO_MODE=true` and a real cluster is read.
2. It SHALL offer: a memory leak for memory-zombie (its limit back to 64Mi), a cursed
   release for cursed-release (an image that does not exist), and an immediate freeze
   for frozen-specter. crash-wraith is broken from the start by design (it shows what
   Argus does when it cannot help), so it gets no button.
3. Chaos SHALL follow steering `tech.md`: only victims in watched namespaces, its own
   client class, the access code always, rate limited, never a delete, never reachable
   from the agent.
4. After a chaos button, the full demo SHALL work through the UI only: the grave
   breaks, Argus investigates, asks (or fixes by itself when the fix is low risk), and
   the grave returns to "Fixed".

### R5: Quality

**User Story:** As any user, I want the dashboard to be fast, clear and usable by
everyone.

#### Acceptance Criteria

1. The dashboard SHALL use three colours only: ink, white and orange (with the greys
   of ink), the landing page's fonts, and Lucide icons. No em dashes in its text.
2. Every state SHALL be an icon and words, never colour alone; text SHALL meet 4.5:1
   contrast; everything SHALL work with the keyboard; focus SHALL be visible.
3. WITH reduced motion, nothing SHALL move: no blinking eyes, no fog drift, no rings.
4. No lag: a burst of events SHALL cause one refresh, not one per event; the incident
   list SHALL be bounded; the graveyard SHALL poll only while the page is visible.
5. The pages SHALL work from 375 px wide without horizontal scrolling.
6. Tests SHALL cover the grave states, the pages and the API endpoints.
