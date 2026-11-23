"""A fix for a pod Argus cannot see waits for a human (found in the Phase 4 exit check).

On the kind cluster, Alertmanager delivered an alert about a frozen-specter pod
that had been deleted a moment before, while the Deployment's new pod was not
created yet.  The evidence had no pod, only the old pod's readiness events and
"0 of 1 replicas ready"; the model diagnosed a hung app with confidence 0.8,
and the restart was applied automatically to an app that was only starting.

Covers:
- propose_fix holds a fix back (reason ``pod_not_found``, with a sentence)
  when the evidence has no pod, and not when it has one or proposes nothing;
  the cooldown, when it also applies, is the reason given.
- Routing sends a held-back fix to a human whatever its risk.
- Through the application on the recorded cluster, with live fixes and with a
  dry run: the stale alert waits for approval and nothing is written.
"""

from __future__ import annotations

import json
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine
from sqlmodel import Session

from app.agents.diagnosis import Diagnosis, IncidentContext
from app.agents.graph import route_after_propose
from app.agents.nodes.propose_fix import propose_fix
from app.agents.state import AgentState
from app.config import Settings
from app.db.models import ActionIntent, Incident, IntentStatus
from app.integrations.clients import Clients
from app.integrations.kubernetes_real import RealKubernetesClient
from app.integrations.llm import LLMCall, LLMProvider
from app.integrations.prometheus import FakeMetricsClient
from app.main import create_app
from tests import kube_fixtures as kf

NS = "crypt"
APP = "frozen-specter"
OLD_POD = "frozen-specter-7fdf8d8665-t89dw"
CODE = "correct-horse-battery-staple"


def _state(*, pod: dict[str, Any] | None) -> AgentState:
    """After analyze: a confident, low-risk restart of frozen-specter."""
    return AgentState(
        incident_id="inc-1",
        pod_name=OLD_POD,
        namespace=NS,
        deployment_name=APP,
        confidence=0.8,
        evidence={"pod": pod, "warnings": [f"No pod was found for '{OLD_POD}'"]},
        diagnosis={
            "category": "not_responding",
            "source": "llm",
            "proposed_actions": [
                {"type": "restart_deployment", "parameters": {}, "reason": "Readiness fails."}
            ],
        },
    )


_POD = {"name": "frozen-specter-5bd869cd7b-dqkpq", "ready": False, "restart_count": 0}


class TestProposeFix:
    @pytest.mark.anyio
    async def test_no_pod_seen_holds_the_fix_back(self) -> None:
        result = await propose_fix(_state(pod=None), Settings())

        assert [a["name"] for a in result["proposed_actions"]] == ["restart_deployment"]
        assert result["held_back"] == {
            "reason": "pod_not_found",
            "note": (
                "Not applied automatically: no pod of frozen-specter could be seen for this "
                f"alert (it named {OLD_POD}), so Argus could not check the app's state; "
                "a human decides."
            ),
        }

    @pytest.mark.anyio
    async def test_a_pod_seen_holds_nothing_back(self) -> None:
        assert "held_back" not in await propose_fix(_state(pod=_POD), Settings())

    @pytest.mark.anyio
    async def test_nothing_proposed_holds_nothing_back(self) -> None:
        state = _state(pod=None)
        state["diagnosis"] = {**state["diagnosis"], "proposed_actions": []}
        assert await propose_fix(state, Settings()) == {"proposed_actions": []}

    @pytest.mark.anyio
    async def test_the_cooldown_is_the_reason_when_both_apply(self, db_engine: Engine) -> None:
        with Session(db_engine) as session:
            earlier = Incident(pod_name=APP, namespace=NS)
            session.add(earlier)
            session.commit()
            session.add(
                ActionIntent(
                    incident_id=earlier.id,
                    action="restart_deployment",
                    namespace=NS,
                    deployment_name=APP,
                    status=IntentStatus.applied,
                    finished_at=datetime.now(UTC) - timedelta(minutes=2),
                )
            )
            session.commit()
        live = Settings(kubernetes_mode="real", dry_run=False, watched_namespaces=[NS])

        result = await propose_fix(_state(pod=None), live)

        assert result["held_back"]["reason"] == "cooldown"

    @pytest.mark.anyio
    async def test_the_route_is_a_human(self) -> None:
        state = _state(pod=None)
        state.update(await propose_fix(state, Settings(watched_namespaces=[NS])))
        assert route_after_propose(state, Settings(watched_namespaces=[NS])) == "await_approval"


# ── Through the application ───────────────────────────────────────────────────


class _AsInTheExitCheck(LLMProvider):
    """Answers as gpt-4o-mini did: a hung app, a restart, confidence 0.8."""

    model = "openai/gpt-4o-mini"

    async def diagnose(
        self, context: IncidentContext, hint: Diagnosis, calls: list[LLMCall] | None = None
    ) -> Diagnosis:
        return Diagnosis.model_validate(
            {
                "root_cause": "The deployment is not responding: its readiness probe fails.",
                "category": "not_responding",
                "confidence": 0.8,
                "reasoning": "0 of 1 replicas are ready and the readiness probe times out.",
                "evidence_refs": ["0 of 1 replica(s) ready", "Readiness probe failed"],
                "proposed_actions": [
                    {"type": "restart_deployment", "parameters": {}, "reason": "It hangs."}
                ],
                "source": "llm",
                "model": self.model,
            }
        )


def _stale(cluster: kf.RecordedCluster) -> None:
    """The moment of the exit check: frozen-specter has no pod, only the old
    pod's readiness events."""
    cluster.core.pods = [p for p in cluster.core.pods if p.metadata.labels.get("app") != APP]
    cluster.core.events.append(
        kf.event(OLD_POD, "Unhealthy", kf.READINESS_PROBE_MESSAGE, count=2340, type_="Warning")
    )


@pytest.fixture(params=[False, True], ids=["live", "dry-run"])
def app_on_a_stale_alert(
    request: pytest.FixtureRequest,
    db_engine: Engine,
    tmp_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[tuple[TestClient, kf.RecordedCluster], None, None]:
    settings = tmp_settings.model_copy(
        update={
            "dry_run": request.param,
            "kubernetes_mode": "real",
            "watched_namespaces": [NS],
            "access_code": SecretStr(CODE),
            "verify_stable_seconds": 0,
        }
    )
    cluster = kf.RecordedCluster(heals=True)
    _stale(cluster)

    def clients(s: Settings) -> Clients:
        return Clients(
            kubernetes=RealKubernetesClient(s, core_api=cluster.core, apps_api=cluster.apps),
            metrics=FakeMetricsClient(s),
            llm=_AsInTheExitCheck(),
        )

    monkeypatch.setattr("app.main.build_clients", clients)
    with TestClient(create_app(settings)) as client:
        yield client, cluster


def test_a_stale_alert_waits_for_a_human_and_writes_nothing(
    app_on_a_stale_alert: tuple[TestClient, kf.RecordedCluster],
) -> None:
    client, cluster = app_on_a_stale_alert
    alert = {
        "status": "firing",
        "labels": {
            "alertname": "ArgusContainerNotResponding",
            "namespace": NS,
            "pod": OLD_POD,
            "container": "app",
            "severity": "critical",
        },
        "fingerprint": "stale",
    }

    created = client.post(
        "/api/v1/webhooks/alertmanager",
        json={"version": "4", "status": "firing", "alerts": [alert]},
    ).json()["created"]

    (incident_id,) = created
    incident = client.get(f"/api/v1/incidents/{incident_id}").json()
    assert incident["evidence"]["pod"] is None
    assert (incident["proposedAction"], incident["risk"]) == ("restart_deployment", "low")
    assert incident["diagnosis"]["confidence"] == 0.8  # enough to run by itself...
    assert incident["status"] == "awaiting_approval"  # ...but a human decides
    assert incident["heldBack"]["reason"] == "pod_not_found"
    assert incident["heldBack"]["fixedAt"] is None
    assert cluster.apps.bodies() == []
    assert json.dumps(incident).count(CODE) == 0
