# Implementation Plan: the haunted dashboard

## Overview

A task is done when the backend gate (ruff, mypy, pytest) and `make frontend-check`
(typecheck, tests, build) pass, the pages are checked in Chrome at 375, 768 and
1440 px with and without reduced motion, and CI is green. One commit per task.

## Tasks

- [x] 1. **P5-T01: The graveyard's data** *(owner: implementation)*

  - `KubernetesClient.list_deployments` (real: one list call; fake: the demo apps;
    base: from ReplicaSets, so test doubles keep working); `PodInfo.started_at` and
    `PodInfo.terminating`.
  - `app/graveyard.py`: `grave_state()` and its one line of detail; Property 1.
  - `GET /api/v1/apps`, each namespace's cluster reads cached 3 s; unreadable
    namespaces in `problems`.
  - `GET /api/v1/incidents?limit=` (1 to 500, default 100).

  *Covers: R1.1, R1.3, R1.7, R5.4*

- [x] 2. **P5-T02: The haunted shell and the graveyard** *(owner: implementation)*

  - Night tokens under `data-theme="night"`; `AppShell` (pages, live dot, mode in
    words, "Unlock" for the access code).
  - `Graveyard`: summary, approval strip, tombstones with icon and words, the owl's
    eyes, fog by severity, frost; the legend; the latest case files; `/incidents`.
  - One refresh per burst of events; the list bounded; apps polled every 10 s only
    while the page is visible.

  *Covers: R1, R5*

- [x] 3. **P5-T03: The case file and the ritual** *(owner: implementation)*

  - Root cause, confidence meter, who diagnosed, actions with risk, the fix as it ran
    (before and after), the check, the timeline, the evidence, the report.
  - `RitualDialog`: "Seal the ritual" and "Banish", each with its plain meaning.

  *Covers: R2, R5*

- [x] 4. **P5-T04: The Summoning Circle** *(owner: implementation)*

  - `GET /api/v1/health/components`: Kubernetes per namespace, Prometheus, the model
    (no call), notifications, the Alertmanager snippet; cached 10 s; Property 3.
  - The page at `/setup`, with "Test Argus" (the former "Summon test incident").

  *Covers: R3, R5*

- [x] 5. **P5-T05: Summon chaos** *(owner: implementation)*

  - `app/demo/chaos.py` (its own client, field manager `argus-chaos`), the recipes,
    the guards and rate limits; `GET/POST /api/v1/chaos`; Property 2.
  - The chaos panel on the graveyard, only in the demo with a real cluster.

  *Covers: R4, R5*

- [x] 6. **P5-T06: The demo through the UI** *(owner: implementation, with the owner)*

  - On the kind cluster with `DEMO_MODE=true`: each chaos button, from the grave
    breaking to "Fixed", through the UI only; approvals from the dashboard and from
    Telegram.
  - Performance: no long task while events arrive in bursts; the dashboard stays
    smooth with 500 incidents in the database.
    Done (2026-11-24, measured in Chrome against a built dashboard): with 500
    incidents every page holds 60 fps and loads without a long task once the
    secondary pages load lazily (the first bundle went from 374 kB to 262 kB; a
    55 ms long task while loading before). Twenty investigations started at once:
    60 fps and no long task while their events stream in. That check found a
    real bug, fixed with it: the request's database session stayed open through
    its background investigation, and the sixteenth concurrent request failed.
  - README and `docs/KIRO-notes.md` (Phase 5).
    Done (2026-11-24): the README says how to run Argus with Docker and how to install
    it in a cluster; the notes have Phase 5. The demo through the UI also ran with
    Argus installed inside a fresh kind cluster (`make cluster-install`): every fixable
    app reached "Fixed", approvals from the dashboard. Then, in the same setup, the
    owner approved from Telegram: Argus asked one second after the alert, the tap was
    recorded three seconds later, and the fix was verified and answered in the thread
    31 seconds after the alert.

  *Covers: R4.4, R5.4*

## Exit criteria

1. A first-time viewer understands every app's state within 5 seconds.
2. The full demo works through the UI only: chaos, incident, approve, fixed.
3. Every page works at 375, 768 and 1440 px, with and without reduced motion.
4. The gates pass and CI is green.
