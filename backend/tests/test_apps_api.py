"""Tests for GET /api/v1/apps (the graveyard) and the bounded incident list.

Covers:
- In fake mode, the five demo apps of a watched namespace, each with its grave:
  healthy, out of memory, crash loop, bad release, not responding.
- The latest incident of an app decides its grave while Argus works on it,
  whether the incident names the Deployment or only the pod of the alert; the
  newest incident counts; incidents of other namespaces do not.
- A namespace Argus may not read is named in ``problems`` with a sentence a
  person can act on, and the other namespaces are still shown.
- The cluster is read once per namespace in 3 seconds however many requests
  come: concurrent requests share one read, and a failed read is kept too.
- GET /api/v1/incidents?limit= returns the newest incidents, 1 to 500, default 100.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlmodel import Session

from app.api.apps import CACHE_SECONDS, ClusterReads, NamespaceRead, problem_message
from app.config import Settings
from app.db.models import Incident, IncidentStatus, Risk, Severity
from app.integrations.clients import Clients
from app.integrations.kubernetes import (
    KubernetesApiError,
    KubernetesError,
    KubernetesTimeoutError,
    PodInfo,
    PreviousLogsUnavailableError,
)
from app.integrations.kubernetes_fake import FakeKubernetesClient
from app.integrations.prometheus import FakeMetricsClient
from app.main import create_app

FORBIDDEN = (
    "Argus may not read this namespace. Bind the argus-agent ClusterRole there "
    "with a RoleBinding (see deploy/argus-rbac.yaml)."
)


class CountingCluster(FakeKubernetesClient):
    """The fake cluster, counting its reads; namespaces in *refuse* answer 403."""

    def __init__(self, settings: Settings, refuse: frozenset[str] = frozenset()) -> None:
        super().__init__(settings)
        self.refuse = refuse
        self.reads: list[str] = []
        self.delay = 0.0

    async def _list_pods(self, namespace: str) -> list[PodInfo]:
        self.reads.append(namespace)
        if self.delay:
            await asyncio.sleep(self.delay)
        if namespace in self.refuse:
            raise KubernetesApiError("list_pods", "pods is forbidden", status=403)
        return await super()._list_pods(namespace)


def _make_incident(session: Session, **kwargs: Any) -> Incident:
    values: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "pod_name": "memory-zombie",
        "namespace": "default",
        "status": IncidentStatus.pending,
        "severity": Severity.medium,
    }
    values.update(kwargs)
    incident = Incident(**values)
    session.add(incident)
    session.commit()
    session.refresh(incident)
    return incident


def _apps(client: TestClient) -> dict[str, dict[str, Any]]:
    response = client.get("/api/v1/apps")
    assert response.status_code == 200
    return {app["name"]: app for app in response.json()["apps"]}


@pytest.fixture()
def cluster_client(
    db_engine: Engine, tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[TestClient, CountingCluster], None, None]:
    """An app watching ``crypt`` (readable) and ``payments`` (403), on a counting
    fake cluster."""
    import app.db.session as db_session_module

    settings = tmp_settings.model_copy(update={"watched_namespaces": ["crypt", "payments"]})
    cluster = CountingCluster(settings, refuse=frozenset({"payments"}))
    monkeypatch.setattr(
        "app.main.build_clients",
        lambda s: Clients(kubernetes=cluster, metrics=FakeMetricsClient(s)),
    )
    with TestClient(create_app(settings)) as test_client:
        yield test_client, cluster
    # The app's lifespan replaced the module engine via init_db(); release it.
    if db_session_module.engine is not db_engine:
        db_session_module.engine.dispose()


# ── The graveyard ─────────────────────────────────────────────────────────────


class TestGraveyard:
    def test_the_five_demo_apps_with_their_graves(self, client: TestClient) -> None:
        response = client.get("/api/v1/apps")
        assert response.status_code == 200
        body = response.json()
        assert body["problems"] == []
        assert [app["name"] for app in body["apps"]] == [
            "crash-wraith",
            "cursed-release",
            "frozen-specter",
            "healthy-ghost",
            "memory-zombie",
        ]
        graves = {app["name"]: (app["state"], app["detail"]) for app in body["apps"]}
        assert graves == {
            "crash-wraith": ("crash_loop", "Crashes on start: 42 restarts, exit code 1"),
            "cursed-release": (
                "bad_release",
                "The image cannot be pulled: cursed-release:2.0-cursed",
            ),
            "frozen-specter": (
                "not_responding",
                "Running, but it does not answer its readiness check",
            ),
            "healthy-ghost": ("healthy", "1 of 1 ready"),
            "memory-zombie": ("out_of_memory", "Killed for using too much memory (64Mi limit)"),
        }

    def test_each_grave_in_camel_case_with_its_counts(self, client: TestClient) -> None:
        body = client.get("/api/v1/apps").json()
        zombie = next(app for app in body["apps"] if app["name"] == "memory-zombie")
        assert zombie == {
            "name": "memory-zombie",
            "namespace": "default",
            "state": "out_of_memory",
            "detail": "Killed for using too much memory (64Mi limit)",
            "severity": "high",
            "replicas": 1,
            "readyReplicas": 0,
            "restarts": 7,
            "victim": True,
            "incident": None,
        }
        healthy = next(app for app in body["apps"] if app["name"] == "healthy-ghost")
        assert (healthy["severity"], healthy["readyReplicas"]) == (None, 1)
        checked_at = datetime.fromisoformat(body["checkedAt"])
        assert checked_at.tzinfo is not None
        assert abs(datetime.now(UTC) - checked_at) < timedelta(minutes=1)

    def test_an_incident_waiting_for_approval_decides_the_grave(
        self, client: TestClient, db_session: Session
    ) -> None:
        incident = _make_incident(
            db_session,
            deployment_name="memory-zombie",
            status=IncidentStatus.awaiting_approval,
            severity=Severity.high,
            proposed_action="set_memory_limit",
            risk=Risk.medium,
        )
        zombie = _apps(client)["memory-zombie"]
        assert (zombie["state"], zombie["detail"], zombie["severity"]) == (
            "awaiting_approval",
            "Wants to raise its memory limit (medium risk)",
            "high",
        )
        assert zombie["incident"]["id"] == incident.id
        assert zombie["incident"]["status"] == "awaiting_approval"
        assert (zombie["incident"]["proposedAction"], zombie["incident"]["risk"]) == (
            "set_memory_limit",
            "medium",
        )
        assert datetime.fromisoformat(zombie["incident"]["createdAt"]).tzinfo is not None

    def test_an_incident_that_names_only_the_pod_finds_its_app(
        self, client: TestClient, db_session: Session
    ) -> None:
        _make_incident(
            db_session,
            pod_name="crash-wraith-7d9f8b6c5d-x2k4q",
            status=IncidentStatus.investigating,
            severity=Severity.critical,
        )
        wraith = _apps(client)["crash-wraith"]
        assert (wraith["state"], wraith["detail"], wraith["severity"]) == (
            "investigating",
            "Argus is reading the evidence",
            "critical",
        )

    def test_the_newest_incident_counts(self, client: TestClient, db_session: Session) -> None:
        now = datetime.now(UTC)
        _make_incident(
            db_session,
            pod_name="healthy-ghost",
            status=IncidentStatus.escalated,
            created_at=now - timedelta(hours=2),
        )
        newest = _make_incident(
            db_session,
            pod_name="healthy-ghost",
            status=IncidentStatus.resolved,
            created_at=now - timedelta(minutes=3),
            actions='[{"name": "restart_deployment", "status": "applied"}]',
        )
        ghost = _apps(client)["healthy-ghost"]
        assert (ghost["state"], ghost["detail"]) == ("resolved", "Fixed just now")
        assert ghost["incident"]["id"] == newest.id

    @pytest.mark.parametrize(
        "actions",
        [
            None,
            "[]",
            '[{"name": "restart_deployment", "status": "dry_run"}]',
            '[{"name": "restart_deployment", "status": "refused"}]',
            "not json",
        ],
    )
    def test_an_incident_closed_without_an_applied_fix_is_not_called_fixed(
        self, client: TestClient, db_session: Session, actions: str | None
    ) -> None:
        # An alert that was already over, or a dry run: resolved, nothing changed.
        incident = _make_incident(
            db_session, pod_name="healthy-ghost", status=IncidentStatus.resolved, actions=actions
        )
        ghost = _apps(client)["healthy-ghost"]
        assert (ghost["state"], ghost["detail"]) == ("healthy", "1 of 1 ready")
        assert ghost["incident"]["id"] == incident.id

    def test_a_handed_over_incident_shows_why(
        self, client: TestClient, db_session: Session
    ) -> None:
        diagnosis = (
            '{"root_cause": "The image tag does not exist.", "escalate": true, '
            '"escalation_reason": "The tag 2.0-cursed was never pushed. Push it or roll back."}'
        )
        _make_incident(
            db_session,
            deployment_name="cursed-release",
            status=IncidentStatus.escalated,
            severity=Severity.medium,
            diagnosis=diagnosis,
        )
        cursed = _apps(client)["cursed-release"]
        assert (cursed["state"], cursed["detail"], cursed["severity"]) == (
            "needs_human",
            "The tag 2.0-cursed was never pushed.",
            "medium",
        )

    def test_incidents_of_other_namespaces_and_gone_apps_do_not_count(
        self, client: TestClient, db_session: Session
    ) -> None:
        _make_incident(
            db_session,
            pod_name="healthy-ghost",
            namespace="elsewhere",
            status=IncidentStatus.awaiting_approval,
        )
        _make_incident(db_session, pod_name="long-gone-app", status=IncidentStatus.investigating)
        apps = _apps(client)
        assert apps["healthy-ghost"]["state"] == "healthy"
        assert apps["healthy-ghost"]["incident"] is None
        assert "long-gone-app" not in apps

    def test_503_until_the_cluster_clients_exist(self, client: TestClient) -> None:
        client.app.state.clients = None  # type: ignore[attr-defined]
        response = client.get("/api/v1/apps")
        assert response.status_code == 503


# ── Namespaces that cannot be read ────────────────────────────────────────────


class TestProblems:
    def test_a_forbidden_namespace_is_named_and_the_others_are_shown(
        self, cluster_client: tuple[TestClient, CountingCluster]
    ) -> None:
        client, _ = cluster_client
        body = client.get("/api/v1/apps").json()
        assert body["problems"] == [{"namespace": "payments", "message": FORBIDDEN}]
        assert len(body["apps"]) == 5
        assert {app["namespace"] for app in body["apps"]} == {"crypt"}

    @pytest.mark.parametrize(
        ("error", "message"),
        [
            (KubernetesApiError("list_pods", "forbidden", status=403), FORBIDDEN),
            (
                KubernetesApiError("list_pods", "not found", status=404),
                "This namespace does not exist in the cluster.",
            ),
            (
                KubernetesTimeoutError("list_pods", 10),
                "The cluster did not answer in time. Argus will try again.",
            ),
            (
                KubernetesApiError("list_pods", "connection refused"),
                "The cluster could not be reached. Argus will try again.",
            ),
            (
                KubernetesApiError("list_pods", "boom", status=500),
                "The cluster could not be read (HTTP 500). Argus will try again.",
            ),
            (
                PreviousLogsUnavailableError("web-1", "no previous run"),
                "The cluster could not be read. Argus will try again.",
            ),
        ],
    )
    def test_each_problem_in_words_a_person_can_act_on(
        self, error: KubernetesError, message: str
    ) -> None:
        assert problem_message(error) == message
        assert "—" not in message


# ── The cache ─────────────────────────────────────────────────────────────────


class TestCache:
    def test_one_read_per_namespace_while_the_answer_is_fresh(
        self, cluster_client: tuple[TestClient, CountingCluster]
    ) -> None:
        client, cluster = cluster_client
        now = [100.0]
        client.app.state.cluster_reads = ClusterReads(clock=lambda: now[0])  # type: ignore[attr-defined]

        for _ in range(5):
            assert client.get("/api/v1/apps").status_code == 200
        assert sorted(cluster.reads) == ["crypt", "payments"]

        now[0] += CACHE_SECONDS - 1
        client.get("/api/v1/apps")
        assert len(cluster.reads) == 2

        now[0] += 1
        body = client.get("/api/v1/apps").json()
        assert sorted(cluster.reads) == ["crypt", "crypt", "payments", "payments"]
        assert body["problems"][0]["namespace"] == "payments"

    @pytest.mark.anyio
    async def test_concurrent_requests_share_one_read(self) -> None:
        cluster = CountingCluster(Settings(watched_namespaces=["crypt"]))
        cluster.delay = 0.05
        reads = ClusterReads()

        results = await asyncio.gather(*(reads.read(cluster, "crypt") for _ in range(8)))

        assert cluster.reads == ["crypt"]
        assert all(result is results[0] for result in results)
        assert isinstance(results[0], NamespaceRead)
        assert len(results[0].deployments) == 5

    @pytest.mark.anyio
    async def test_a_failed_read_is_kept_and_tried_again_later(self) -> None:
        cluster = CountingCluster(
            Settings(watched_namespaces=["payments"]), refuse=frozenset({"payments"})
        )
        now = [0.0]
        reads = ClusterReads(clock=lambda: now[0])

        first = await reads.read(cluster, "payments")
        second = await reads.read(cluster, "payments")
        assert isinstance(first, KubernetesApiError)
        assert second is first
        assert cluster.reads == ["payments"]

        now[0] += CACHE_SECONDS
        assert isinstance(await reads.read(cluster, "payments"), KubernetesApiError)
        assert cluster.reads == ["payments", "payments"]


# ── The bounded incident list ─────────────────────────────────────────────────


class TestIncidentLimit:
    def test_the_newest_up_to_the_limit(self, client: TestClient, db_session: Session) -> None:
        now = datetime.now(UTC)
        made = [
            _make_incident(
                db_session, pod_name=f"app-{age}", created_at=now - timedelta(minutes=age)
            )
            for age in (30, 20, 10)
        ]
        response = client.get("/api/v1/incidents", params={"limit": 2})
        assert response.status_code == 200
        assert [item["id"] for item in response.json()] == [made[2].id, made[1].id]
        assert len(client.get("/api/v1/incidents").json()) == 3

    def test_the_default_is_100(self, client: TestClient, db_session: Session) -> None:
        now = datetime.now(UTC)
        db_session.add_all(
            Incident(
                pod_name=f"app-{index}",
                namespace="default",
                created_at=now - timedelta(seconds=index),
            )
            for index in range(101)
        )
        db_session.commit()
        listed = client.get("/api/v1/incidents").json()
        assert len(listed) == 100
        assert listed[0]["podName"] == "app-0"

    @pytest.mark.parametrize("limit", [0, -1, 501, "many"])
    def test_a_limit_outside_1_to_500_is_refused(
        self, client: TestClient, limit: int | str
    ) -> None:
        response = client.get("/api/v1/incidents", params={"limit": limit})
        assert response.status_code == 422

    @pytest.mark.parametrize("limit", [1, 500])
    def test_the_bounds_are_allowed(self, client: TestClient, limit: int) -> None:
        assert client.get("/api/v1/incidents", params={"limit": limit}).status_code == 200
