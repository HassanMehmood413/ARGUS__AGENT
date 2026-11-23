"""Tests for an alert whose cause is already gone (Phase 4 exit check, third finding).

Alertmanager delivered an alert about the memory-zombie pod that the fix had
just replaced, a minute after the fix.  The model called the app healthy and
still proposed a fix; the incident went to a human for an app that was fine.

``alert_already_over`` closes such an alert from the evidence alone, without
the model, only when everything says it is over:
- the alert names a pod, and that pod no longer exists;
- the current pod is running and ready, has never restarted, and has no
  warning events;
- the Deployment's rollout is complete and every replica is ready.

Anything less, and the alert is diagnosed as usual.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.agents.diagnosis import IncidentContext
from app.agents.evidence import DeploymentEvidence, EventEvidence, Evidence, PodEvidence
from app.agents.patterns import alert_already_over

GONE = "memory-zombie-7df6797bc5-5nhhz"
CURRENT = "memory-zombie-7b5b5fdbd6-xbpxq"


def _pod(**overrides: Any) -> PodEvidence:
    values: dict[str, Any] = {
        "name": CURRENT,
        "namespace": "crypt",
        "phase": "Running",
        "status": "Running",
        "restart_count": 0,
        "image": "python:3.11-alpine",
        "node": "argus-control-plane",
        "container": "app",
        "ready": True,
        **overrides,
    }
    return PodEvidence(**values)


def _deployment(**overrides: Any) -> DeploymentEvidence:
    values: dict[str, Any] = {
        "name": "memory-zombie",
        "revision": 4,
        "replicas": 1,
        "ready_replicas": 1,
        "updated_replicas": 1,
        **overrides,
    }
    return DeploymentEvidence(**values)


def _event(reason: str, type_: str) -> EventEvidence:
    return EventEvidence(
        reason=reason,
        message=reason,
        count=1,
        type=type_,
        first_time="2026-11-23T10:36:00Z",
        last_time="2026-11-23T10:36:00Z",
    )


def _context(
    target: str = GONE,
    pod: PodEvidence | None = None,
    deployment: DeploymentEvidence | None = None,
    events: list[EventEvidence] | None = None,
    *,
    no_pod: bool = False,
    no_deployment: bool = False,
) -> IncidentContext:
    evidence = Evidence(
        pod=None if no_pod else (pod or _pod()),
        deployment=None if no_deployment else (deployment or _deployment()),
        events=events if events is not None else [_event("Started", "Normal")],
    )
    return IncidentContext(
        pod_name=target, deployment_name="memory-zombie", namespace="crypt", evidence=evidence
    )


def test_an_alert_about_a_replaced_pod_of_a_healthy_app_is_over() -> None:
    diagnosis = alert_already_over(_context())

    assert diagnosis is not None
    assert (diagnosis.category, diagnosis.source, diagnosis.confidence) == ("healthy", "rules", 1.0)
    assert diagnosis.proposed_actions == []
    assert diagnosis.escalate is False
    assert diagnosis.root_cause == (
        f"The alert is about pod {GONE}, which no longer exists. The current pod {CURRENT} "
        "is running and ready and has not restarted, and every replica of memory-zombie is "
        "ready: what the alert describes is already over."
    )
    assert diagnosis.evidence_refs == [
        f"pod {GONE}: no longer exists",
        f"pod {CURRENT}: Running and ready, 0 restarts, no warning events",
        "Deployment memory-zombie: 1 of 1 replicas ready, rollout complete",
    ]


@pytest.mark.parametrize(
    ("case", "context"),
    [
        ("the alert's own pod", _context(target=CURRENT)),
        ("an alert about the Deployment", _context(target="memory-zombie")),
        ("no pod to look at", _context(no_pod=True)),
        ("no Deployment", _context(no_deployment=True)),
        ("not ready", _context(pod=_pod(ready=False))),
        ("restarted", _context(pod=_pod(restart_count=1))),
        ("waiting", _context(pod=_pod(status="CrashLoopBackOff"))),
        ("pending", _context(pod=_pod(phase="Pending", status="Pending"))),
        ("a warning event", _context(events=[_event("BackOff", "Warning")])),
        (
            "a replica not ready",
            _context(deployment=_deployment(replicas=2, ready_replicas=1, updated_replicas=2)),
        ),
        ("a rollout in progress", _context(deployment=_deployment(updated_replicas=0))),
        (
            "scaled to zero",
            _context(deployment=_deployment(replicas=0, ready_replicas=0, updated_replicas=0)),
        ),
    ],
)
def test_anything_less_is_diagnosed_as_usual(case: str, context: IncidentContext) -> None:
    assert alert_already_over(context) is None, case
