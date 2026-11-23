"""Phase 4 integration tests: real fixes through the whole application.

The application runs as it would against a cluster with live fixes:
``DRY_RUN=false``, ``KUBERNETES_MODE=real``, an ``ACCESS_CODE``, a
``WEBHOOK_TOKEN`` and a notification endpoint.  The stand-ins are at the very
edge only: the official Kubernetes API objects are the recorded cluster
(``tests.kube_fixtures.RecordedCluster``), whose fake AppsV1Api applies each
patch the way the API server does and then reports the app recovered, and the
notification endpoint is an ``httpx.MockTransport``.  No test opens a network
connection.

Journeys (the Phase 4 exit criteria, on recorded data):
1. memory-zombie: approved with a name and the access code; the memory limit
   becomes 128Mi; verified healthy; resolved.
2. cursed-release: approved; rolled back to the healthy revision; resolved.
3. crash-wraith: escalated, and nothing is written.
4. frozen-specter: restarted automatically, verified, resolved; when it
   freezes again, the new incident waits for a human (cooldown).
5. Each fix shows its snapshots and changes; the timeline shows every step,
   with the approver's name.
6. A message reaches the configured endpoint with a link to the incident, and
   says in plain words what happened and what was done (R12).
7. Without the access code a decision is refused with 401 and changes nothing.

Found in the exit check: an alert about a pod that was replaced meanwhile,
while every current pod is healthy, is already over: resolved without asking
the model, nothing written.  An alert about a pod that is running and ready,
with a model that calls it "not responding", restarts nothing and goes to a
human, also outside any cooldown.

Property 1 (Hypothesis): with DRY_RUN=true, for any victim and any decision,
no write reaches the cluster.
"""

from __future__ import annotations

import json
from collections.abc import Generator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, event, given
from hypothesis import settings as h_settings
from hypothesis import strategies as st
from pydantic import SecretStr
from sqlalchemy import Engine, delete
from sqlmodel import Session

from app.agents.diagnosis import Diagnosis, IncidentContext
from app.api.deps import ACCESS_CODE_HEADER
from app.config import Settings
from app.db.models import ActionIntent, Incident, IncidentEvent
from app.integrations.clients import Clients
from app.integrations.kubernetes_real import RealKubernetesClient
from app.integrations.llm import FakeLLM, LLMCall, LLMProvider
from app.integrations.notify import Notifier
from app.integrations.prometheus import FakeMetricsClient
from app.main import create_app
from tests import kube_fixtures as kf

CODE = "correct-horse-battery-staple"
TOKEN = "webhook-token-for-tests"
NOTIFY = "http://localhost:8099/argus"
WEBHOOK = "/api/v1/webhooks/alertmanager"
PATCH = "patch_namespaced_deployment"


class Stage:
    """The recorded cluster, the notification endpoint and the application."""

    def __init__(self, settings: Settings, llm: LLMProvider | None = None) -> None:
        self.settings = settings
        self.cluster = kf.RecordedCluster(heals=True)
        self.messages: list[dict[str, Any]] = []
        self.client: TestClient | None = None
        self.llm = llm or FakeLLM()

    def _endpoint(self, request: httpx.Request) -> httpx.Response:
        self.messages.append(json.loads(request.content))
        return httpx.Response(204)

    def clients(self, settings: Settings) -> Clients:
        return Clients(
            kubernetes=RealKubernetesClient(
                settings, core_api=self.cluster.core, apps_api=self.cluster.apps
            ),
            metrics=FakeMetricsClient(settings),
            llm=self.llm,
            notifier=Notifier(settings, httpx.MockTransport(self._endpoint)),
        )

    @property
    def http(self) -> TestClient:
        assert self.client is not None
        return self.client

    @property
    def patches(self) -> list[Any]:
        return self.cluster.apps.bodies()

    def alert(self, alertname: str, pod: str, fingerprint: str | None = None) -> str:
        """Send one firing alert; return the incident it created."""
        alert = {
            "status": "firing",
            "labels": {
                "alertname": alertname,
                "namespace": kf.NAMESPACE,
                "pod": pod,
                "container": "app",
                "severity": "critical",
            },
            "annotations": {"summary": f"{pod} needs attention"},
            "startsAt": "2026-11-23T10:20:00.000Z",
            "fingerprint": fingerprint or f"{alertname}-{pod}",
        }
        response = self.http.post(
            WEBHOOK,
            json={"version": "4", "status": "firing", "alerts": [alert]},
            headers={"Authorization": f"Bearer {TOKEN}"},
        )
        assert response.status_code == 200, response.text
        (incident_id,) = response.json()["created"]
        return str(incident_id)

    def decide(self, incident_id: str, approved: bool, code: str | None = CODE) -> Any:
        headers = {ACCESS_CODE_HEADER: code} if code is not None else {}
        return self.http.post(
            f"/api/v1/incidents/{incident_id}/decision",
            json={"approved": approved, "approver": "Ada", "reason": "checked the evidence"},
            headers=headers,
        )

    def incident(self, incident_id: str) -> dict[str, Any]:
        response = self.http.get(f"/api/v1/incidents/{incident_id}")
        assert response.status_code == 200
        body: dict[str, Any] = response.json()
        return body

    def timeline(self, incident_id: str) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = self.http.get(
            f"/api/v1/incidents/{incident_id}/events"
        ).json()
        return events


def _live(tmp_settings: Settings) -> Settings:
    return tmp_settings.model_copy(
        update={
            "dry_run": False,
            "kubernetes_mode": "real",
            "watched_namespaces": [kf.NAMESPACE],
            "access_code": SecretStr(CODE),
            "webhook_token": SecretStr(TOKEN),
            "notify_webhook_url": SecretStr(NOTIFY),
            "public_base_url": "http://localhost:5173",
            "verify_stable_seconds": 0,
        }
    )


@pytest.fixture()
def stage(
    db_engine: Engine, tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> Generator[Stage, None, None]:
    stage = Stage(_live(tmp_settings))
    monkeypatch.setattr("app.main.build_clients", stage.clients)
    with TestClient(create_app(stage.settings)) as client:
        stage.client = client
        yield stage


def _types(timeline: list[dict[str, Any]]) -> list[str]:
    return [event["type"] for event in timeline]


def _in_order(types: list[str], *expected: str) -> bool:
    """*expected* appear in *types* in this order (not necessarily adjacent)."""
    position = 0
    for event_type in types:
        if position < len(expected) and event_type == expected[position]:
            position += 1
    return position == len(expected)


# ── 1, 5, 6: memory-zombie ────────────────────────────────────────────────────


def test_memory_zombie_is_fixed_after_approval_and_verified(stage: Stage) -> None:
    incident_id = stage.alert("ArgusContainerOOMKilled", kf.ZOMBIE_POD)
    waiting = stage.incident(incident_id)
    assert waiting["status"] == "awaiting_approval"
    assert waiting["proposedAction"] == "set_memory_limit"
    assert stage.patches == []

    # 6: the approver is told, with a link to the incident.
    (message,) = stage.messages
    assert message["status"] == "awaiting_approval"
    assert message["url"] == f"http://localhost:5173/incidents/{incident_id}"
    assert message["headline"] == "🟡 memory-zombie in crypt needs your OK"
    assert (
        "\nWhat I want to do: Raise the memory limit of container app from 64Mi to 128Mi.\n"
        in message["text"]
    )

    assert stage.decide(incident_id, approved=True).status_code == 200

    done = stage.incident(incident_id)
    assert done["status"] == "resolved"
    assert (done["decision"], done["decidedBy"]) == ("approved", "Ada")
    (record,) = done["actions"]
    assert (record["name"], record["status"]) == ("set_memory_limit", "applied")
    assert record["changes"] == [
        {"field": "container app memory limit", "before": "64Mi", "after": "128Mi"}
    ]
    assert record["before"]["containers"][0]["memoryLimit"] == "64Mi"
    assert record["after"]["containers"][0]["memoryLimit"] == "128Mi"
    assert done["verification"]["outcome"] == "healthy"
    live = stage.cluster.apps.deployment_named("memory-zombie")
    assert live.spec.template.spec.containers[0].resources.limits["memory"] == "128Mi"
    assert len(stage.patches) == 1

    # 5: every step, with the approver's name.
    timeline = stage.timeline(incident_id)
    assert _in_order(
        _types(timeline),
        "fix_proposed",
        "awaiting_approval",
        "notification_sent",
        "decision_recorded",
        "fix_started",
        "action_finished",
        "fix_applied",
        "verification_started",
        "verification_finished",
        "report_written",
    )
    (decided,) = [e for e in timeline if e["type"] == "decision_recorded"]
    assert decided["payload"]["approver"] == "Ada"
    assert "Human decision: approved by Ada" in done["report"]

    # R12: the follow-up says who decided and what came of it.
    assert [m["status"] for m in stage.messages] == ["awaiting_approval", "resolved"]
    assert stage.messages[1]["text"].startswith(
        "✅ memory-zombie in crypt is healthy again\n\n"
        "What I did: I raised the memory limit of container app from 64Mi to 128Mi, "
        "as approved by Ada.\n"
        "Result: healthy and stable right after the fix.\n"
    )


# ── 2: cursed-release ─────────────────────────────────────────────────────────


def test_cursed_release_is_rolled_back_after_approval(stage: Stage) -> None:
    incident_id = stage.alert("ArgusContainerImagePullFailed", kf.CURSED_BROKEN_POD)
    assert stage.incident(incident_id)["proposedAction"] == "rollback_deployment"

    assert stage.decide(incident_id, approved=True).status_code == 200

    done = stage.incident(incident_id)
    assert done["status"] == "resolved"
    (record,) = done["actions"]
    assert record["params"]["revision"] == 1
    assert record["changes"] == [
        {"field": "container app image", "before": "busybox:2.0-cursed", "after": "busybox:1.36"}
    ]
    (body,) = stage.patches
    assert body[0]["path"] == "/spec/template"

    asked, told = stage.messages
    assert (
        "\nWhat I want to do: Roll cursed-release back to revision 1 (the one before): "
        "image busybox:2.0-cursed → busybox:1.36.\n"
    ) in asked["text"]
    assert (
        "\nWhat I did: I rolled cursed-release back to revision 1: container app image "
        "busybox:2.0-cursed → busybox:1.36, as approved by Ada.\n"
    ) in told["text"]


# ── 3: crash-wraith ───────────────────────────────────────────────────────────


def test_crash_wraith_is_escalated_and_nothing_is_written(stage: Stage) -> None:
    incident_id = stage.alert("ArgusContainerCrashLooping", kf.WRAITH_POD)

    done = stage.incident(incident_id)
    assert done["status"] == "escalated"
    assert done["actions"] == []
    assert stage.patches == []
    assert [m["status"] for m in stage.messages] == ["escalated"]
    (message,) = stage.messages
    assert message["headline"] == "🔴 crash-wraith in crypt needs a human"
    assert "\nWhy I am not fixing it: " in message["text"]
    assert "\nI changed nothing.\n" in message["text"]


# ── 4: frozen-specter, and the cooldown ───────────────────────────────────────


def test_frozen_specter_is_restarted_and_a_second_freeze_waits_for_a_human(
    stage: Stage,
) -> None:
    first = stage.alert("ArgusContainerNotResponding", kf.SPECTER_POD)
    done = stage.incident(first)
    assert done["status"] == "resolved"
    assert done["decision"] is None  # automatic: low risk, certain
    assert done["actions"][0]["name"] == "restart_deployment"
    assert done["verification"]["outcome"] == "healthy"

    # R12: fixed by itself, and said so.
    (told,) = stage.messages
    assert told["headline"] == "✅ frozen-specter in crypt is healthy again"
    assert "\nWhat I did: I restarted frozen-specter (a rolling restart).\n" in told["text"]
    assert "so I did it without asking.\n" in told["text"]

    # A few minutes later the new pod freezes too.
    frozen = "frozen-specter-healed2-frozen"
    stage.cluster.core.pods = [
        p for p in stage.cluster.core.pods if p.metadata.labels.get("app") != "frozen-specter"
    ] + [
        kf.pod(
            frozen,
            "frozen-specter",
            statuses=[kf.container_status(kf.running(), ready=False)],
            owner_name="frozen-specter-healed2",
        )
    ]
    stage.cluster.core.events.append(
        kf.event(frozen, "Unhealthy", kf.READINESS_PROBE_MESSAGE, count=12, type_="Warning")
    )
    second = stage.alert("ArgusContainerNotResponding", frozen, fingerprint="again")

    waiting = stage.incident(second)
    assert waiting["status"] == "awaiting_approval"
    assert waiting["heldBack"]["incidentId"] == first
    assert waiting["heldBack"]["note"].startswith("Not applied automatically")
    assert len(stage.patches) == 1  # only the first restart

    asked = stage.messages[-1]
    assert asked["status"] == "awaiting_approval"
    assert "\nWhy I ask: I already fixed frozen-specter at " in asked["text"]
    assert "within 30 minutes of a fix, a human decides." in asked["text"]


# ── 7: the access code ────────────────────────────────────────────────────────


def test_a_decision_without_the_access_code_is_refused(stage: Stage) -> None:
    incident_id = stage.alert("ArgusContainerOOMKilled", kf.ZOMBIE_POD)

    for code in (None, "not-the-code-at-all"):
        refused = stage.decide(incident_id, approved=True, code=code)
        assert refused.status_code == 401

    still = stage.incident(incident_id)
    assert (still["status"], still["decision"], still["decidedBy"]) == (
        "awaiting_approval",
        None,
        None,
    )
    assert stage.patches == []


# ── Found in the exit check: a restart for a pod that is ready ────────────────


class _SeesAHungApp(LLMProvider):
    """Answers as gpt-4o-mini did about a healthy pod: "not responding", 0.8."""

    model = "openai/gpt-4o-mini"

    def __init__(self) -> None:
        self.asked = 0

    async def diagnose(
        self, context: IncidentContext, hint: Diagnosis, calls: list[LLMCall] | None = None
    ) -> Diagnosis:
        self.asked += 1
        return Diagnosis.model_validate(
            {
                "root_cause": (
                    "The application is running and ready, but it may not be functioning "
                    "correctly as it is not responding to requests."
                ),
                "category": "not_responding",
                "confidence": 0.8,
                "reasoning": "It may not answer requests.",
                "evidence_refs": ["pod status: Running and ready (0 restarts, no warnings)"],
                "proposed_actions": [
                    {"type": "restart_deployment", "parameters": {}, "reason": "It may hang."}
                ],
                "source": "llm",
                "model": self.model,
            }
        )


@pytest.fixture()
def misled_stage(
    db_engine: Engine, tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> Generator[Stage, None, None]:
    stage = Stage(_live(tmp_settings), llm=_SeesAHungApp())
    monkeypatch.setattr("app.main.build_clients", stage.clients)
    with TestClient(create_app(stage.settings)) as client:
        stage.client = client
        yield stage


def test_an_alert_about_a_replaced_pod_is_already_over(misled_stage: Stage) -> None:
    """The alert names a pod that no longer exists; healthy-ghost's current pod
    is running and ready, never restarted, and every replica is ready.  The
    alert is over: resolved, without asking the model, and said calmly."""
    gone = "healthy-ghost-775fb9784d-zzzzz"

    incident_id = misled_stage.alert("ArgusContainerNotResponding", gone)

    incident = misled_stage.incident(incident_id)
    assert incident["evidence"]["pod"]["name"] == kf.GHOST_POD
    assert any(
        warning.startswith(f"The pod in the alert ({gone}) no longer exists")
        for warning in incident["evidence"]["warnings"]
    )
    assert incident["status"] == "resolved"
    assert (incident["diagnosis"]["category"], incident["diagnosis"]["source"]) == (
        "healthy",
        "rules",
    )
    assert incident["diagnosis"]["rootCause"].startswith(
        f"The alert is about pod {gone}, which no longer exists."
    )
    llm = misled_stage.llm
    assert isinstance(llm, _SeesAHungApp)
    assert llm.asked == 0
    assert misled_stage.patches == []
    (told,) = misled_stage.messages
    assert told["headline"] == "✅ healthy-ghost in crypt looks healthy"
    assert "\nNothing needed fixing, so I changed nothing.\n" in told["text"]


def test_a_pod_that_is_ready_is_never_restarted_whatever_the_model_says(
    misled_stage: Stage,
) -> None:
    """The alert names healthy-ghost's pod itself, which is running and ready.
    The model's restart is dropped and a human is told why, although no
    cooldown applies."""
    incident_id = misled_stage.alert("ArgusContainerNotResponding", kf.GHOST_POD)

    incident = misled_stage.incident(incident_id)
    assert incident["evidence"]["pod"]["ready"] is True
    assert incident["status"] == "escalated"
    assert incident["heldBack"] is None
    assert incident["diagnosis"]["escalationReason"].startswith(
        f"Pod {kf.GHOST_POD} is running and ready"
    )
    assert misled_stage.patches == []
    assert [m["status"] for m in misled_stage.messages] == ["escalated"]


# ── Property 1: a dry run never writes ────────────────────────────────────────

_VICTIMS = [
    ("ArgusContainerOOMKilled", kf.ZOMBIE_POD),
    ("ArgusContainerImagePullFailed", kf.CURSED_BROKEN_POD),
    ("ArgusContainerCrashLooping", kf.WRAITH_POD),
    ("ArgusContainerNotResponding", kf.SPECTER_POD),
    ("ArgusContainerCrashLooping", kf.GHOST_POD),
]


@pytest.fixture()
def dry_stage(
    db_engine: Engine, tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[Stage, Engine], None, None]:
    settings = _live(tmp_settings).model_copy(update={"dry_run": True})
    stage = Stage(settings)
    monkeypatch.setattr("app.main.build_clients", stage.clients)
    with TestClient(create_app(settings)) as client:
        stage.client = client
        yield stage, db_engine


@h_settings(
    max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(victim=st.sampled_from(_VICTIMS), decision=st.sampled_from([None, True, False]))
def test_property_1_a_dry_run_never_writes(
    dry_stage: tuple[Stage, Engine], victim: tuple[str, str], decision: bool | None
) -> None:
    stage, engine = dry_stage
    with Session(engine) as session:  # each example starts with no open incident
        for table in (IncidentEvent, ActionIntent, Incident):
            session.exec(delete(table))  # type: ignore[call-overload]
        session.commit()

    incident_id = stage.alert(*victim)
    waiting = stage.incident(incident_id)["status"] == "awaiting_approval"
    if decision is not None and waiting:
        assert stage.decide(incident_id, approved=decision).status_code == 200
    event(
        "approved"
        if decision and waiting
        else "rejected"
        if waiting and decision is False
        else "no decision"
    )

    assert PATCH not in {name for name, _, _ in stage.cluster.apps.calls}
    assert stage.incident(incident_id)["verification"] is None
