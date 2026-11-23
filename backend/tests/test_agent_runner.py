"""Tests for app.api.agent (the agent runner) — task T10.

Covers:
- run_agent on the low-risk path: incident ends 'resolved' with report,
  confidence, proposed action and risk stored; events arrive in order.
- run_agent with a medium-risk proposal: incident ends 'awaiting_approval' and
  an `awaiting_approval` event is published at the moment the graph pauses.
- resume_agent: 'approved' applies the fix, 'rejected' applies nothing, and the
  investigation is continued, not restarted.
- Ordering: the incident row is updated BEFORE the matching event is published,
  so a dashboard that re-fetches on every event never sees stale data.
- Failure handling: unwatched namespace, DRY_RUN=false, a decision with no
  paused run, an invalid decision and an unknown incident all end in a
  controlled 'failed' state with an `error` event — never 'resolved', never an
  unhandled exception.
- A live fix on the recorded cluster (P4-T03): the statuses ``fixing`` and
  ``verifying`` are stored before the events that announce them; the incident
  ends 'resolved' only when the app recovered, 'escalated' when it did not.

Uses the per-test temporary database for both incidents and checkpoints.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine
from sqlmodel import Session, select

from app.agents.nodes import verify as verify_module
from app.api import agent as agent_module
from app.api.agent import resume_agent, run_agent
from app.api.stream import AgentEvent
from app.config import Settings
from app.db.models import Incident, IncidentEvent, IncidentStatus, Risk
from app.integrations.clients import Clients
from app.integrations.kubernetes_real import RealKubernetesClient
from app.integrations.prometheus import FakeMetricsClient
from tests import kube_fixtures as kf

Drain = Callable[[], list[AgentEvent]]


@pytest.fixture()
def incident_id(db_session: Session) -> str:
    """A freshly created incident in the watched `default` namespace."""
    inc = Incident(pod_name="frozen-specter", namespace="default")
    db_session.add(inc)
    db_session.commit()
    return inc.id


def _load(engine: Engine, incident_id: str) -> Incident:
    with Session(engine) as session:
        inc = session.get(Incident, incident_id)
        assert inc is not None
        return inc


def _types(events: list[AgentEvent]) -> list[str]:
    return [event.type for event in events]


def _nodes(events: list[AgentEvent]) -> list[str]:
    return [event.payload["node"] for event in events if event.type == "node_entered"]


# ── run_agent ─────────────────────────────────────────────────────────────────


class TestRunAgentLowRisk:
    @pytest.mark.anyio
    async def test_incident_is_resolved_and_fully_recorded(
        self, incident_id: str, db_engine: Engine, tmp_settings: Settings
    ) -> None:
        await run_agent(incident_id, "frozen-specter", "default", tmp_settings)

        inc = _load(db_engine, incident_id)
        assert inc.status is IncidentStatus.resolved
        assert inc.confidence == 1.0
        assert inc.proposed_action == "restart_deployment"
        assert inc.risk is Risk.low
        assert inc.decision is None
        assert inc.deployment_name == "frozen-specter"
        assert inc.report is not None
        assert "would restart_deployment frozen-specter in default" in inc.report
        assert "**Time to resolution:**" in inc.report

        # Evidence and diagnosis are stored for the dashboard and the audit trail.
        assert inc.evidence is not None
        assert inc.diagnosis is not None
        assert json.loads(inc.evidence)["pod"]["status"] == "Running"
        assert json.loads(inc.evidence)["pod"]["ready"] is False
        diagnosis = json.loads(inc.diagnosis)
        assert diagnosis["category"] == "not_responding"
        assert diagnosis["evidence_refs"]

    @pytest.mark.anyio
    async def test_events_are_published_in_order(
        self,
        incident_id: str,
        db_engine: Engine,
        tmp_settings: Settings,
        published_events: Drain,
    ) -> None:
        await run_agent(incident_id, "frozen-specter", "default", tmp_settings)
        events = published_events()

        assert _types(events) == [
            "node_entered",       # start
            "node_entered",       # collect_evidence
            "node_entered",       # analyze
            "analysis_complete",
            "node_entered",       # propose_fix
            "fix_proposed",
            "fix_started",        # apply_fix starts (status fixing)
            "action_finished",    # the restart (a dry run)
            "node_entered",       # apply_fix
            "fix_applied",
            "node_entered",       # verify (a dry run: nothing to verify)
            "node_entered",       # summarize
            "report_written",
        ]
        assert _nodes(events) == [
            "start", "collect_evidence", "analyze", "propose_fix", "apply_fix", "verify",
            "summarize",
        ]
        assert {event.incident_id for event in events} == {incident_id}

    @pytest.mark.anyio
    async def test_event_payloads(
        self, incident_id: str, db_engine: Engine, tmp_settings: Settings, published_events: Drain
    ) -> None:
        await run_agent(incident_id, "frozen-specter", "default", tmp_settings)
        by_type = {event.type: event.payload for event in published_events()}

        assert by_type["analysis_complete"]["confidence"] == 1.0
        assert by_type["analysis_complete"]["category"] == "not_responding"
        assert "stopped responding" in by_type["analysis_complete"]["root_cause"]
        assert by_type["analysis_complete"]["escalate"] is False
        assert by_type["analysis_complete"]["source"] == "rules"
        assert by_type["fix_proposed"] == {
            "proposed_actions": [{"name": "restart_deployment", "risk": "low"}],
            "risk": "low",
            "held_back": None,
        }
        assert by_type["fix_applied"]["results"][0]["status"] == "dry_run"
        assert by_type["report_written"]["status"] == "resolved"
        assert by_type["report_written"]["report_length"] > 0

    @pytest.mark.anyio
    async def test_the_records_are_stored_before_fix_applied_is_announced(
        self,
        incident_id: str,
        db_engine: Engine,
        tmp_settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        stored_at_announcement: list[str | None] = []
        original = agent_module.broadcaster.broadcast

        async def _check(event: AgentEvent) -> None:
            if event.type == "fix_applied":
                stored_at_announcement.append(_load(db_engine, event.incident_id).actions)
            await original(event)

        monkeypatch.setattr(agent_module.broadcaster, "broadcast", _check)
        await run_agent(incident_id, "frozen-specter", "default", tmp_settings)

        (stored,) = stored_at_announcement
        assert stored is not None
        (record,) = json.loads(stored)
        assert (record["name"], record["status"]) == ("restart_deployment", "dry_run")
        assert json.loads(_load(db_engine, incident_id).actions or "[]") == [record]


class TestEventLog:
    """Every broadcast event is also stored, in the same order (task T18)."""

    @staticmethod
    def _stored(engine: Engine, incident_id: str) -> list[IncidentEvent]:
        with Session(engine) as session:
            return list(
                session.exec(
                    select(IncidentEvent)
                    .where(IncidentEvent.incident_id == incident_id)
                    .order_by(IncidentEvent.id)  # type: ignore[arg-type]
                ).all()
            )

    @pytest.mark.anyio
    async def test_stored_events_match_the_broadcast_events(
        self, incident_id: str, db_engine: Engine, tmp_settings: Settings, published_events: Drain
    ) -> None:
        await run_agent(incident_id, "frozen-specter", "default", tmp_settings)

        broadcast = published_events()
        stored = self._stored(db_engine, incident_id)

        assert [event.type for event in stored] == _types(broadcast)
        assert [json.loads(event.payload) for event in stored] == [
            event.payload for event in broadcast
        ]

    @pytest.mark.anyio
    async def test_log_continues_across_pause_and_resume(
        self,
        incident_id: str,
        db_engine: Engine,
        tmp_settings: Settings,
        medium_risk_proposal: None,
    ) -> None:
        await run_agent(incident_id, "frozen-specter", "default", tmp_settings)
        await resume_agent(incident_id, "approved", "ok", tmp_settings)

        types = [event.type for event in self._stored(db_engine, incident_id)]
        assert types.index("awaiting_approval") < types.index("fix_applied")
        assert types[-1] == "report_written"

    @pytest.mark.anyio
    async def test_failure_is_logged_too(
        self, incident_id: str, db_engine: Engine, tmp_settings: Settings
    ) -> None:
        live = tmp_settings.model_copy(update={"dry_run": False})
        await run_agent(incident_id, "frozen-specter", "default", live)

        last = self._stored(db_engine, incident_id)[-1]
        assert last.type == "error"
        assert "cannot change a cluster" in json.loads(last.payload)["message"]

    @pytest.mark.anyio
    async def test_event_is_stored_before_it_is_broadcast(
        self,
        incident_id: str,
        db_engine: Engine,
        tmp_settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A client that fetches the timeline on an event must already find it there."""
        counts_at_broadcast: list[int] = []
        original = agent_module.broadcaster.broadcast

        async def _counting_broadcast(event: AgentEvent) -> None:
            counts_at_broadcast.append(len(self._stored(db_engine, event.incident_id)))
            await original(event)

        monkeypatch.setattr(agent_module.broadcaster, "broadcast", _counting_broadcast)
        await run_agent(incident_id, "frozen-specter", "default", tmp_settings)

        assert counts_at_broadcast == list(range(1, len(counts_at_broadcast) + 1))

    @pytest.mark.anyio
    async def test_a_failing_event_log_does_not_stop_the_investigation(
        self,
        incident_id: str,
        db_engine: Engine,
        tmp_settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
        published_events: Drain,
    ) -> None:
        def _broken_store(*args: object, **kwargs: object) -> None:
            raise RuntimeError("event log unavailable")

        monkeypatch.setattr(agent_module, "_store_event", _broken_store)
        await run_agent(incident_id, "frozen-specter", "default", tmp_settings)

        assert _load(db_engine, incident_id).status is IncidentStatus.resolved
        assert _types(published_events())[-1] == "report_written"

    @pytest.mark.anyio
    async def test_no_events_are_stored_for_an_unknown_incident(
        self, db_engine: Engine, tmp_settings: Settings
    ) -> None:
        await run_agent("does-not-exist", "frozen-specter", "default", tmp_settings)
        assert self._stored(db_engine, "does-not-exist") == []


class TestRunAgentNeedsApproval:
    @pytest.mark.anyio
    async def test_incident_waits_and_event_is_published_when_paused(
        self,
        incident_id: str,
        db_engine: Engine,
        tmp_settings: Settings,
        medium_risk_proposal: None,
        published_events: Drain,
    ) -> None:
        await run_agent(incident_id, "frozen-specter", "default", tmp_settings)

        inc = _load(db_engine, incident_id)
        assert inc.status is IncidentStatus.awaiting_approval
        assert inc.proposed_action == "rollback_deployment"
        assert inc.risk is Risk.medium
        assert inc.report is None

        events = published_events()
        assert _types(events)[-1] == "awaiting_approval"
        assert events[-1].payload["proposed_actions"] == [
            {"name": "rollback_deployment", "risk": "medium"}
        ]
        assert "fix_applied" not in _types(events)
        assert "apply_fix" not in _nodes(events)


# ── resume_agent ──────────────────────────────────────────────────────────────


class TestResumeAgent:
    @pytest.mark.anyio
    async def test_approve_applies_fix_without_restarting_the_investigation(
        self,
        incident_id: str,
        db_engine: Engine,
        tmp_settings: Settings,
        medium_risk_proposal: None,
        published_events: Drain,
    ) -> None:
        await run_agent(incident_id, "frozen-specter", "default", tmp_settings)
        published_events()  # discard the first run's events

        await resume_agent(incident_id, "approved", "go ahead", tmp_settings)

        inc = _load(db_engine, incident_id)
        assert inc.status is IncidentStatus.resolved
        assert inc.report is not None
        assert "would rollback_deployment frozen-specter in default" in inc.report
        assert "go ahead" in inc.report

        events = published_events()
        assert _nodes(events) == ["await_approval", "apply_fix", "verify", "summarize"]
        assert _types(events)[-1] == "report_written"

    @pytest.mark.anyio
    async def test_reject_applies_nothing(
        self,
        incident_id: str,
        db_engine: Engine,
        tmp_settings: Settings,
        medium_risk_proposal: None,
        published_events: Drain,
    ) -> None:
        await run_agent(incident_id, "frozen-specter", "default", tmp_settings)
        published_events()

        await resume_agent(incident_id, "rejected", "not now", tmp_settings)

        inc = _load(db_engine, incident_id)
        assert inc.status is IncidentStatus.rejected
        assert inc.report is not None
        assert "No actions were applied." in inc.report

        events = published_events()
        assert _nodes(events) == ["await_approval", "summarize"]
        assert "fix_applied" not in _types(events)
        assert events[-1].payload["status"] == "rejected"

    @pytest.mark.anyio
    async def test_decision_without_a_paused_run_fails_and_runs_nothing(
        self, incident_id: str, db_engine: Engine, tmp_settings: Settings, published_events: Drain
    ) -> None:
        """No checkpoint to resume: refuse, do not start a fresh investigation."""
        await resume_agent(incident_id, "approved", None, tmp_settings)

        inc = _load(db_engine, incident_id)
        assert inc.status is IncidentStatus.failed
        assert inc.report is not None
        assert "no run paused for approval" in inc.report

        events = published_events()
        assert _types(events) == ["error"]

    @pytest.mark.anyio
    async def test_decision_on_a_finished_run_cannot_reapply_the_fix(
        self, incident_id: str, db_engine: Engine, tmp_settings: Settings, published_events: Drain
    ) -> None:
        await run_agent(incident_id, "frozen-specter", "default", tmp_settings)
        published_events()

        await resume_agent(incident_id, "approved", None, tmp_settings)

        events = published_events()
        assert _types(events) == ["error"]
        assert "fix_applied" not in _types(events)

    @pytest.mark.anyio
    async def test_invalid_decision_fails(
        self,
        incident_id: str,
        db_engine: Engine,
        tmp_settings: Settings,
        medium_risk_proposal: None,
        published_events: Drain,
    ) -> None:
        await run_agent(incident_id, "frozen-specter", "default", tmp_settings)
        published_events()

        await resume_agent(incident_id, "maybe", None, tmp_settings)

        assert _load(db_engine, incident_id).status is IncidentStatus.failed
        assert _types(published_events()) == ["error"]


# ── Ordering guarantee ────────────────────────────────────────────────────────


class TestDatabaseIsUpdatedBeforeEvents:
    @pytest.fixture()
    def status_at_event(
        self, db_engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> dict[str, IncidentStatus]:
        """Record the incident status stored in the DB when each event is published."""
        seen: dict[str, IncidentStatus] = {}
        original = agent_module.broadcaster.broadcast

        async def _recording_broadcast(event: AgentEvent) -> None:
            with Session(db_engine) as session:
                inc = session.get(Incident, event.incident_id)
                if inc is not None:
                    seen[event.type] = inc.status
            await original(event)

        monkeypatch.setattr(agent_module.broadcaster, "broadcast", _recording_broadcast)
        return seen

    @pytest.mark.anyio
    async def test_resolved_is_stored_before_report_written(
        self,
        incident_id: str,
        tmp_settings: Settings,
        status_at_event: dict[str, IncidentStatus],
    ) -> None:
        await run_agent(incident_id, "frozen-specter", "default", tmp_settings)
        assert status_at_event["report_written"] is IncidentStatus.resolved
        assert status_at_event["analysis_complete"] is IncidentStatus.investigating

    @pytest.mark.anyio
    async def test_awaiting_approval_is_stored_before_its_event(
        self,
        incident_id: str,
        tmp_settings: Settings,
        medium_risk_proposal: None,
        status_at_event: dict[str, IncidentStatus],
    ) -> None:
        await run_agent(incident_id, "frozen-specter", "default", tmp_settings)
        assert status_at_event["awaiting_approval"] is IncidentStatus.awaiting_approval


# ── Failure handling ──────────────────────────────────────────────────────────


class TestRunAgentFailures:
    @pytest.mark.anyio
    async def test_unwatched_namespace_fails_without_proposing_anything(
        self,
        db_session: Session,
        db_engine: Engine,
        tmp_settings: Settings,
        published_events: Drain,
    ) -> None:
        inc = Incident(pod_name="coredns", namespace="kube-system")
        db_session.add(inc)
        db_session.commit()
        incident_id = inc.id

        await run_agent(incident_id, "coredns", "kube-system", tmp_settings)

        stored = _load(db_engine, incident_id)
        assert stored.status is IncidentStatus.failed
        assert stored.proposed_action is None
        assert stored.report is not None
        assert "kube-system" in stored.report

        events = published_events()
        assert _types(events) == ["node_entered", "error"]
        assert "NamespaceNotWatchedError" in events[-1].payload["message"]

    @pytest.mark.anyio
    async def test_a_live_run_on_the_fake_cluster_fails_instead_of_reporting_a_fake_fix(
        self, incident_id: str, db_engine: Engine, tmp_settings: Settings, published_events: Drain
    ) -> None:
        """The built-in data cannot be changed (startup refuses this setup; this
        is the backstop)."""
        live = tmp_settings.model_copy(update={"dry_run": False})

        await run_agent(incident_id, "frozen-specter", "default", live)

        inc = _load(db_engine, incident_id)
        assert inc.status is IncidentStatus.failed
        assert inc.report is not None
        assert "FakeKubernetesClient cannot change a cluster" in inc.report

        types = _types(published_events())
        assert types[-1] == "error"
        assert "fix_applied" not in types
        assert "report_written" not in types

    @pytest.mark.anyio
    async def test_unknown_incident_does_not_raise(
        self, db_engine: Engine, tmp_settings: Settings
    ) -> None:
        await run_agent("does-not-exist", "frozen-specter", "default", tmp_settings)


# ── A live fix, verified (P4-T03) ─────────────────────────────────────────────


class TestLiveFixIsVerified:
    """frozen-specter on the recorded cluster with DRY_RUN=false: the rules
    restart it automatically (low risk, certain)."""

    @pytest.fixture()
    def live(self, tmp_settings: Settings) -> Settings:
        return tmp_settings.model_copy(
            update={
                "dry_run": False,
                "kubernetes_mode": "real",
                "watched_namespaces": ["crypt"],
                "verify_stable_seconds": 0,
            }
        )

    @staticmethod
    def _clients(settings: Settings, cluster: kf.RecordedCluster) -> Clients:
        client = RealKubernetesClient(settings, core_api=cluster.core, apps_api=cluster.apps)
        return Clients(kubernetes=client, metrics=FakeMetricsClient(settings))

    @staticmethod
    def _status_at_each_event(
        monkeypatch: pytest.MonkeyPatch, engine: Engine
    ) -> list[tuple[str, str]]:
        seen: list[tuple[str, str]] = []
        original = agent_module.broadcaster.broadcast

        async def _record(event: AgentEvent) -> None:
            seen.append((event.type, _load(engine, event.incident_id).status.value))
            await original(event)

        monkeypatch.setattr(agent_module.broadcaster, "broadcast", _record)
        return seen

    @pytest.mark.anyio
    async def test_a_fix_that_works_is_resolved(
        self,
        incident_id: str,
        db_engine: Engine,
        live: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        cluster = kf.RecordedCluster(heals=True)
        seen = self._status_at_each_event(monkeypatch, db_engine)

        await run_agent(
            incident_id, "frozen-specter", "crypt", live, clients=self._clients(live, cluster)
        )

        status_at = dict(seen)
        assert status_at["fix_started"] == "fixing"
        assert status_at["fix_applied"] == "fixing"
        assert status_at["verification_started"] == "verifying"
        assert status_at["verification_finished"] == "verifying"
        assert status_at["report_written"] == "resolved"
        types = [event_type for event_type, _ in seen]
        assert types.index("fix_started") < types.index("fix_applied")
        assert types.index("fix_applied") < types.index("verification_started")
        assert types.index("verification_finished") < types.index("report_written")

        inc = _load(db_engine, incident_id)
        assert inc.status is IncidentStatus.resolved
        assert len(cluster.apps.bodies()) == 1
        (record,) = json.loads(inc.actions or "[]")
        assert (record["name"], record["status"]) == ("restart_deployment", "applied")
        verification = json.loads(inc.verification or "{}")
        assert verification["outcome"] == "healthy"
        assert verification["detail"].endswith("every pod running and ready")
        assert inc.report is not None
        assert "## Verification" in inc.report

    @pytest.mark.anyio
    async def test_a_fix_after_which_the_app_does_not_recover_goes_to_a_human(
        self,
        incident_id: str,
        db_engine: Engine,
        live: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        cluster = kf.RecordedCluster(heals=False)
        clock = {"now": 0.0}

        async def _pause(seconds: float) -> None:
            clock["now"] += seconds

        monkeypatch.setattr(verify_module, "_now", lambda: clock["now"])
        monkeypatch.setattr(verify_module, "_pause", _pause)

        await run_agent(
            incident_id, "frozen-specter", "crypt", live, clients=self._clients(live, cluster)
        )

        inc = _load(db_engine, incident_id)
        assert inc.status is IncidentStatus.escalated
        verification = json.loads(inc.verification or "{}")
        assert (verification["outcome"], verification["seconds"]) == ("not_recovered", 120.0)
        assert inc.diagnosis is not None
        reason = json.loads(inc.diagnosis)["escalation_reason"]
        assert reason.startswith(
            "The fix was applied, but the app did not recover within 120 seconds: "
        )
        assert "the rollout has not started yet" in reason

    @pytest.mark.anyio
    async def test_an_error_after_the_write_says_what_was_applied(
        self,
        incident_id: str,
        db_engine: Engine,
        live: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The failure note never claims that nothing was changed when the
        cluster took a write before the error."""
        cluster = kf.RecordedCluster(heals=True)

        async def _broken(*args: object, **kwargs: object) -> None:
            raise RuntimeError("the verification broke")

        monkeypatch.setattr(verify_module, "observe", _broken)

        await run_agent(
            incident_id, "frozen-specter", "crypt", live, clients=self._clients(live, cluster)
        )

        inc = _load(db_engine, incident_id)
        assert inc.status is IncidentStatus.failed
        assert inc.report is not None
        assert (
            "The agent run stopped with an error. Applied before the error: Started a rolling "
            "restart of frozen-specter in crypt."
        ) in inc.report
        assert "No change was made" not in inc.report
        assert "RuntimeError: the verification broke" in inc.report

    @pytest.mark.anyio
    async def test_a_dry_run_is_neither_written_nor_verified(
        self,
        incident_id: str,
        db_engine: Engine,
        tmp_settings: Settings,
        published_events: Drain,
    ) -> None:
        await run_agent(incident_id, "frozen-specter", "default", tmp_settings)

        types = _types(published_events())
        assert "fix_started" in types
        assert "verification_started" not in types
        assert "verification_finished" not in types
        inc = _load(db_engine, incident_id)
        assert inc.status is IncidentStatus.resolved
        assert inc.verification is None


# ── The audit trail (P4-T06) ──────────────────────────────────────────────────


class TestAuditTrail:
    @pytest.mark.anyio
    async def test_the_decision_is_the_first_event_of_the_resumed_run(
        self,
        incident_id: str,
        db_engine: Engine,
        tmp_settings: Settings,
        medium_risk_proposal: None,
        published_events: Drain,
    ) -> None:
        await run_agent(incident_id, "frozen-specter", "default", tmp_settings)
        published_events()  # the investigation, up to the pause
        decided_at = datetime(2026, 11, 23, 10, 43, tzinfo=UTC)
        with Session(db_engine) as session:
            inc = session.get(Incident, incident_id)
            assert inc is not None
            inc.status = IncidentStatus.investigating
            inc.decision = "approved"
            inc.decided_by = "Ada"
            inc.decided_at = decided_at
            session.add(inc)
            session.commit()

        await resume_agent(
            incident_id, "approved", "rollback is fine", tmp_settings, approver="Ada"
        )

        events = published_events()
        first = events[0]
        assert first.type == "decision_recorded"
        assert first.payload == {
            "decision": "approved",
            "approver": "Ada",
            "reason": "rollback is fine",
            "decided_at": decided_at.isoformat(),
        }
        report = _load(db_engine, incident_id).report
        assert report is not None
        assert "Human decision: approved by Ada" in report

    @pytest.mark.anyio
    async def test_each_action_is_announced_without_its_snapshots(
        self, incident_id: str, db_engine: Engine, tmp_settings: Settings, published_events: Drain
    ) -> None:
        await run_agent(incident_id, "frozen-specter", "default", tmp_settings)

        events = published_events()
        (finished,) = [e for e in events if e.type == "action_finished"]
        assert set(finished.payload) == {
            "name",
            "params",
            "status",
            "message",
            "changes",
            "started_at",
            "finished_at",
        }
        assert (finished.payload["name"], finished.payload["status"]) == (
            "restart_deployment",
            "dry_run",
        )
        types = _types(events)
        assert types.index("fix_started") < types.index("action_finished")
        assert types.index("action_finished") < types.index("fix_applied")
