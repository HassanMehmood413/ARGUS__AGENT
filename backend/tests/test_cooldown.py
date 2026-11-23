"""Tests for the cooldown after a fix (Phase 4, P4-T04).

Covers:
- last_applied_fix: the newest action applied to the Deployment by another
  incident within the window; refused, failed, uncertain and unfinished
  actions, other Deployments and namespaces, and the incident itself do not
  count.
- propose_fix: ``held_back`` with when, by which incident, until when and a
  sentence; nothing after the window, with FIX_COOLDOWN_MINUTES=0, in a dry
  run, or when nothing is proposed.
- Routing and apply_fix: a held-back fix waits for a human whatever its risk,
  and runs once a human approved it.
- Through the application on the recorded cluster: the incident waits for
  approval, the reason is stored, announced and returned by the API, the
  report gives it; after approval the fix is applied and verified.

Property 4 (Hypothesis): for any history of fixes and any new fix, a fix of a
Deployment that was fixed less than FIX_COOLDOWN_MINUTES ago (by another
incident) is never routed to apply_fix without a human.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, given
from hypothesis import settings as h_settings
from hypothesis import strategies as st
from sqlalchemy import Engine, delete
from sqlmodel import Session

from app.actions.intents import last_applied_fix
from app.actions.registry import ApprovalRequiredError
from app.agents.graph import route_after_propose
from app.agents.nodes.apply_fix import apply_fix
from app.agents.nodes.propose_fix import propose_fix
from app.agents.nodes.summarize import summarize
from app.agents.state import AgentState
from app.api.agent import resume_agent, run_agent
from app.config import Settings
from app.db.models import ActionIntent, Incident, IncidentStatus, IntentStatus
from app.integrations.clients import Clients
from app.integrations.kubernetes_real import RealKubernetesClient
from app.integrations.prometheus import FakeMetricsClient
from app.main import create_app
from tests import kube_fixtures as kf

NS = "crypt"
APP = "frozen-specter"
LIVE = Settings(kubernetes_mode="real", dry_run=False, watched_namespaces=[NS])


def _incident(engine: Engine, status: IncidentStatus = IncidentStatus.investigating) -> str:
    with Session(engine) as session:
        incident = Incident(pod_name=APP, namespace=NS, status=status)
        session.add(incident)
        session.commit()
        return incident.id


def _fixed(
    engine: Engine,
    incident_id: str,
    *,
    minutes_ago: float,
    status: IntentStatus = IntentStatus.applied,
    deployment: str = APP,
    namespace: str = NS,
    action: str = "restart_deployment",
) -> None:
    """An action of an earlier fix, finished *minutes_ago*."""
    with Session(engine) as session:
        session.add(
            ActionIntent(
                incident_id=incident_id,
                action=action,
                namespace=namespace,
                deployment_name=deployment,
                status=status,
                finished_at=datetime.now(UTC) - timedelta(minutes=minutes_ago),
            )
        )
        session.commit()


def _restart_proposed(incident_id: str) -> AgentState:
    """The state after analyze for frozen-specter: a confident, low-risk restart."""
    return AgentState(
        incident_id=incident_id,
        pod_name=APP,
        namespace=NS,
        deployment_name=APP,
        confidence=1.0,
        # The pod is seen; without one the fix is held back for another reason
        # (see test_unseen_pod.py).
        evidence={"pod": {"name": f"{APP}-5bd869cd7b-dqkpq", "ready": False}},
        diagnosis={
            "category": "not_responding",
            "source": "rules",
            "proposed_actions": [
                {"type": "restart_deployment", "parameters": {}, "reason": "It hangs."}
            ],
        },
    )


def _since(minutes: int) -> datetime:
    return datetime.now(UTC) - timedelta(minutes=minutes)


# ── last_applied_fix ──────────────────────────────────────────────────────────


class TestLastAppliedFix:
    def test_the_newest_fix_within_the_window(self, db_engine: Engine) -> None:
        earlier, later, now = _incident(db_engine), _incident(db_engine), _incident(db_engine)
        _fixed(db_engine, earlier, minutes_ago=20)
        _fixed(db_engine, later, minutes_ago=5, action="scale_deployment")

        last = last_applied_fix(NS, APP, _since(30), now)

        assert last is not None
        assert (last.incident_id, last.action) == (later, "scale_deployment")

    def test_nothing_outside_the_window(self, db_engine: Engine) -> None:
        _fixed(db_engine, _incident(db_engine), minutes_ago=31)
        assert last_applied_fix(NS, APP, _since(30), _incident(db_engine)) is None

    @pytest.mark.parametrize(
        "status",
        [IntentStatus.started, IntentStatus.refused, IntentStatus.failed, IntentStatus.uncertain],
    )
    def test_only_applied_actions_count(self, db_engine: Engine, status: IntentStatus) -> None:
        _fixed(db_engine, _incident(db_engine), minutes_ago=1, status=status)
        assert last_applied_fix(NS, APP, _since(30), _incident(db_engine)) is None

    def test_other_deployments_namespaces_and_the_incident_itself_do_not_count(
        self, db_engine: Engine
    ) -> None:
        other, itself = _incident(db_engine), _incident(db_engine)
        _fixed(db_engine, other, minutes_ago=1, deployment="memory-zombie")
        _fixed(db_engine, other, minutes_ago=1, namespace="default", action="scale_deployment")
        _fixed(db_engine, itself, minutes_ago=1)
        assert last_applied_fix(NS, APP, _since(30), itself) is None


# ── propose_fix ───────────────────────────────────────────────────────────────


class TestProposeFix:
    @pytest.mark.anyio
    async def test_a_fix_within_the_window_is_held_back(self, db_engine: Engine) -> None:
        earlier, now = _incident(db_engine), _incident(db_engine)
        _fixed(db_engine, earlier, minutes_ago=10)

        result = await propose_fix(_restart_proposed(now), LIVE)

        held_back = result["held_back"]
        assert held_back["reason"] == "cooldown"
        assert (held_back["incident_id"], held_back["action"], held_back["minutes"]) == (
            earlier,
            "restart_deployment",
            30,
        )
        fixed_at = datetime.fromisoformat(held_back["fixed_at"])
        assert datetime.fromisoformat(held_back["until"]) - fixed_at == timedelta(minutes=30)
        assert held_back["note"] == (
            f"Not applied automatically: frozen-specter was fixed at {fixed_at:%H:%M} UTC "
            f"(restart_deployment, incident {earlier}); within 30 minutes of a fix a human "
            "decides."
        )
        assert [a["name"] for a in result["proposed_actions"]] == ["restart_deployment"]

    @pytest.mark.anyio
    async def test_not_after_the_window(self, db_engine: Engine) -> None:
        _fixed(db_engine, _incident(db_engine), minutes_ago=31)
        result = await propose_fix(_restart_proposed(_incident(db_engine)), LIVE)
        assert "held_back" not in result

    @pytest.mark.anyio
    async def test_not_when_the_cooldown_is_off(self, db_engine: Engine) -> None:
        _fixed(db_engine, _incident(db_engine), minutes_ago=1)
        off = LIVE.model_copy(update={"fix_cooldown_minutes": 0})
        assert "held_back" not in await propose_fix(_restart_proposed(_incident(db_engine)), off)

    @pytest.mark.anyio
    async def test_not_in_a_dry_run(self) -> None:
        """A dry run writes nothing, so it reads no history (no database needed)."""
        result = await propose_fix(_restart_proposed("inc-1"), Settings())
        assert "held_back" not in result

    @pytest.mark.anyio
    async def test_not_when_nothing_is_proposed(self, db_engine: Engine) -> None:
        _fixed(db_engine, _incident(db_engine), minutes_ago=1)
        state = _restart_proposed(_incident(db_engine))
        state["diagnosis"] = {**state["diagnosis"], "proposed_actions": []}
        result = await propose_fix(state, LIVE)
        assert result == {"proposed_actions": []}


# ── Routing, apply_fix and the report ─────────────────────────────────────────


def _held(incident_id: str = "inc-0") -> dict[str, Any]:
    return {
        "reason": "cooldown",
        "fixed_at": "2026-11-23T10:42:00+00:00",
        "incident_id": incident_id,
        "action": "restart_deployment",
        "until": "2026-11-23T11:12:00+00:00",
        "minutes": 30,
        "note": "Not applied automatically: frozen-specter was fixed at 10:42 UTC.",
    }


class TestRoutingAndApproval:
    def test_a_held_back_fix_waits_for_a_human_whatever_its_risk(self) -> None:
        state = AgentState(
            proposed_actions=[
                {"name": "restart_deployment", "risk": "low", "params": {"namespace": NS}}
            ],
            confidence=1.0,
        )
        assert route_after_propose(state, LIVE) == "apply_fix"
        state["held_back"] = _held()
        assert route_after_propose(state, LIVE) == "await_approval"

    @pytest.mark.anyio
    async def test_apply_fix_refuses_it_without_a_human(self) -> None:
        state = AgentState(
            incident_id="inc-1",
            proposed_actions=[
                {"name": "restart_deployment", "risk": "low", "params": {"namespace": NS}}
            ],
            confidence=1.0,
            held_back=_held(),
        )
        with pytest.raises(ApprovalRequiredError):
            await apply_fix(state, Settings(watched_namespaces=[NS]))

    @pytest.mark.anyio
    async def test_the_report_gives_the_reason_with_the_decision(self) -> None:
        state = AgentState(
            incident_id="inc-1",
            decision="approved",
            held_back=_held(),
            fix_outcome="dry_run",
            action_results=[{"status": "dry_run", "message": "would restart_deployment"}],
        )
        report = (await summarize(state))["report"]
        assert (
            "## Decision\n\nNot applied automatically: frozen-specter was fixed at 10:42 UTC.\n"
            "Human decision: approved"
        ) in report


# ── Through the application ───────────────────────────────────────────────────


class TestThroughTheApplication:
    @pytest.fixture()
    def live(self, tmp_settings: Settings) -> Settings:
        return tmp_settings.model_copy(
            update={
                "dry_run": False,
                "kubernetes_mode": "real",
                "watched_namespaces": [NS],
                "verify_stable_seconds": 0,
            }
        )

    @pytest.mark.anyio
    async def test_a_second_fix_soon_after_the_first_waits_for_a_human(
        self, db_engine: Engine, live: Settings
    ) -> None:
        cluster = kf.RecordedCluster(heals=True)
        client = RealKubernetesClient(live, core_api=cluster.core, apps_api=cluster.apps)
        clients = Clients(kubernetes=client, metrics=FakeMetricsClient(live))
        earlier = _incident(db_engine)
        _fixed(db_engine, earlier, minutes_ago=4)
        incident_id = _incident(db_engine, IncidentStatus.pending)

        await run_agent(incident_id, APP, NS, live, clients=clients)

        with Session(db_engine) as session:
            incident = session.get(Incident, incident_id)
            assert incident is not None
            assert incident.status is IncidentStatus.awaiting_approval
            held_back = json.loads(incident.held_back or "{}")
        assert held_back["incident_id"] == earlier
        assert cluster.apps.bodies() == []

        # The human decides: the fix runs, is verified, and the incident is resolved.
        with Session(db_engine) as session:
            incident = session.get(Incident, incident_id)
            assert incident is not None
            incident.status = IncidentStatus.investigating
            incident.decision = "approved"
            session.add(incident)
            session.commit()
        await resume_agent(incident_id, "approved", None, live, clients=clients)

        with Session(db_engine) as session:
            incident = session.get(Incident, incident_id)
            assert incident is not None
            assert incident.status is IncidentStatus.resolved
            assert incident.report is not None
            assert held_back["note"] in incident.report
        assert len(cluster.apps.bodies()) == 1

    def test_the_api_returns_the_reason(
        self, db_engine: Engine, db_session: Session, tmp_settings: Settings
    ) -> None:
        incident = Incident(
            pod_name=APP,
            namespace=NS,
            status=IncidentStatus.awaiting_approval,
            held_back=json.dumps(_held()),
        )
        db_session.add(incident)
        db_session.commit()

        with TestClient(create_app(tmp_settings)) as client:
            body = client.get(f"/api/v1/incidents/{incident.id}").json()

        assert body["heldBack"] == {
            "reason": "cooldown",
            "fixedAt": "2026-11-23T10:42:00Z",
            "incidentId": "inc-0",
            "action": "restart_deployment",
            "until": "2026-11-23T11:12:00Z",
            "minutes": 30,
            "note": "Not applied automatically: frozen-specter was fixed at 10:42 UTC.",
        }


# ── Property 4: the cooldown holds ────────────────────────────────────────────

_HISTORY = st.lists(
    st.tuples(
        st.integers(0, 90),  # minutes ago
        st.sampled_from(list(IntentStatus)),
        st.booleans(),  # the same Deployment
        st.booleans(),  # the same incident
    ),
    max_size=6,
)


@h_settings(
    max_examples=120, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(history=_HISTORY, cooldown=st.sampled_from([0, 10, 30]))
def test_property_4_the_cooldown_holds(
    db_engine: Engine, history: list[tuple[int, IntentStatus, bool, bool]], cooldown: int
) -> None:
    with Session(db_engine) as session:
        session.exec(delete(ActionIntent))  # type: ignore[call-overload]
        session.commit()
    settings = LIVE.model_copy(update={"fix_cooldown_minutes": cooldown})
    incident_id = _incident(db_engine)
    for index, (minutes_ago, status, same_deployment, same_incident) in enumerate(history):
        # One intent per (incident, action), as the table enforces.
        _fixed(
            db_engine,
            incident_id if same_incident else _incident(db_engine),
            minutes_ago=minutes_ago,
            status=status,
            deployment=APP if same_deployment else f"other-{uuid.uuid4().hex[:6]}",
            action=f"action-{index}",
        )

    state = _restart_proposed(incident_id)
    state.update(asyncio.run(propose_fix(state, settings)))
    route = route_after_propose(state, settings)

    fixed_recently = cooldown > 0 and any(
        status is IntentStatus.applied and same_deployment and not same_incident and m < cooldown
        for m, status, same_deployment, same_incident in history
    )
    assert route == ("await_approval" if fixed_recently else "apply_fix")
