"""Tests for the Phase 2 behaviour of the Alertmanager webhook.

(Label extraction, severity mapping and the basic duplicate rule are covered
in test_api.py.)

Covers:
- WEBHOOK_TOKEN: when set, only a matching bearer token is accepted, and the
  token never appears in a response or a log line.
- One problem, one incident: a firing alert is identified by its fingerprint
  and start time; an open incident for the same Deployment absorbs every
  further alert about it.
- A target that cannot be a Kubernetes object name is skipped.
- Agent runs started by the webhook use the application's clients.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Generator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine
from sqlmodel import Session, select

from app.api.webhooks import AlertmanagerAlert, alert_fingerprint
from app.config import Settings
from app.db.models import Incident, IncidentSource, IncidentStatus
from app.integrations.clients import Clients
from app.integrations.kubernetes_fake import FakeKubernetesClient
from app.integrations.prometheus import FakeMetricsClient
from app.main import create_app

URL = "/api/v1/webhooks/alertmanager"
TOKEN = "s3cret-webhook-token-0123456789"
T1 = "2026-11-22T10:00:00.000Z"
T2 = "2026-11-22T11:30:00.000Z"


def _alert(
    starts_at: str | None = None, fingerprint: str | None = None, **labels: str
) -> dict[str, Any]:
    merged = {"namespace": "default", "deployment": "ghost-app", "severity": "critical", **labels}
    alert: dict[str, Any] = {"status": "firing", "labels": merged, "annotations": {}}
    if starts_at is not None:
        alert["startsAt"] = starts_at
    if fingerprint is not None:
        alert["fingerprint"] = fingerprint
    return alert


def _post(client: TestClient, *alerts: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
    resp = client.post(URL, json={"alerts": list(alerts)}, **kwargs)
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    return body


def _status(client: TestClient, incident_id: str) -> str:
    return str(client.get(f"/api/v1/incidents/{incident_id}").json()["status"])


ClientFactory = Callable[..., TestClient]


@pytest.fixture()
def make_client(db_engine: Engine, tmp_settings: Settings) -> Generator[ClientFactory, None, None]:
    """Build a TestClient for an app whose settings differ from the defaults."""
    opened: list[TestClient] = []

    def _make(**overrides: Any) -> TestClient:
        app = create_app(tmp_settings.model_copy(update=overrides))
        test_client = TestClient(app)
        test_client.__enter__()
        opened.append(test_client)
        return test_client

    yield _make
    for test_client in opened:
        test_client.__exit__(None, None, None)


# ── WEBHOOK_TOKEN ─────────────────────────────────────────────────────────────


class TestWebhookToken:
    @pytest.fixture()
    def secured(self, make_client: ClientFactory) -> TestClient:
        return make_client(webhook_token=SecretStr(TOKEN))

    def test_correct_token_is_accepted(self, secured: TestClient) -> None:
        body = _post(secured, _alert(), headers={"Authorization": f"Bearer {TOKEN}"})
        assert len(body["created"]) == 1

    def test_scheme_is_case_insensitive(self, secured: TestClient) -> None:
        body = _post(secured, _alert(), headers={"Authorization": f"bearer {TOKEN}"})
        assert len(body["created"]) == 1

    @pytest.mark.parametrize(
        "headers",
        [
            {},
            {"Authorization": "Bearer wrong-token"},
            {"Authorization": f"Bearer {TOKEN}x"},
            {"Authorization": f"Bearer {TOKEN[:-1]}"},
            {"Authorization": "Bearer"},
            {"Authorization": "Bearer "},
            {"Authorization": TOKEN},
            {"Authorization": f"Basic {TOKEN}"},
            {"Authorization": f"Token {TOKEN}"},
            {"X-Webhook-Token": TOKEN},
        ],
    )
    def test_anything_else_is_rejected(
        self, secured: TestClient, db_session: Session, headers: dict[str, str]
    ) -> None:
        resp = secured.post(URL, json={"alerts": [_alert()]}, headers=headers)

        assert resp.status_code == 401
        assert resp.headers["WWW-Authenticate"] == "Bearer"
        assert resp.json() == {"detail": "Missing or invalid webhook token."}
        assert db_session.exec(select(Incident)).all() == []

    def test_token_in_the_query_string_is_not_accepted(self, secured: TestClient) -> None:
        resp = secured.post(f"{URL}?token={TOKEN}", json={"alerts": [_alert()]})
        assert resp.status_code == 401

    def test_authentication_comes_before_payload_validation(self, secured: TestClient) -> None:
        """A caller without the token learns nothing about what the endpoint expects."""
        resp = secured.post(URL, json={"alerts": "not-a-list"})
        assert resp.status_code == 401

    def test_token_never_appears_in_a_response_or_a_log(
        self, secured: TestClient, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.DEBUG):
            rejected = secured.post(
                URL, json={"alerts": [_alert()]}, headers={"Authorization": "Bearer nope"}
            )
            accepted = secured.post(
                URL, json={"alerts": [_alert()]}, headers={"Authorization": f"Bearer {TOKEN}"}
            )
            health = secured.get("/api/v1/health")

        assert TOKEN not in rejected.text + accepted.text + health.text
        assert TOKEN not in caplog.text
        assert "rejected a request without a valid token" in caplog.text

    def test_other_endpoints_do_not_ask_for_the_webhook_token(self, secured: TestClient) -> None:
        assert secured.get("/api/v1/incidents").status_code == 200
        assert secured.get("/api/v1/health").status_code == 200
        assert secured.post("/api/v1/incidents", json={"scenario": "crash_loop"}).status_code == 201

    def test_without_a_configured_token_any_caller_is_accepted(self, client: TestClient) -> None:
        assert len(_post(client, _alert())["created"]) == 1
        again = _alert(deployment="other-app")
        body = _post(client, again, headers={"Authorization": "Bearer whatever"})
        assert len(body["created"]) == 1

    def test_setting_is_masked(self) -> None:
        settings = Settings(webhook_token=SecretStr(TOKEN))
        assert TOKEN not in repr(settings)
        assert TOKEN not in str(settings.model_dump())
        assert settings.webhook_token.get_secret_value() == TOKEN


# ── One alert, one incident ───────────────────────────────────────────────────


class TestSameAlert:
    def test_fingerprint_includes_the_start_time(self) -> None:
        first = AlertmanagerAlert.model_validate(_alert(T1, "abc123"))
        later = AlertmanagerAlert.model_validate(_alert(T2, "abc123"))
        undated = AlertmanagerAlert.model_validate(_alert(None, "abc123"))

        assert alert_fingerprint(first) == f"abc123@{T1}"
        assert alert_fingerprint(first) != alert_fingerprint(later)
        assert alert_fingerprint(undated) == "abc123"

    def test_label_hash_fallback_also_carries_the_start_time(self) -> None:
        dated = AlertmanagerAlert.model_validate(_alert(T1))
        undated = AlertmanagerAlert.model_validate(_alert())
        assert alert_fingerprint(dated) == f"{alert_fingerprint(undated)}@{T1}"

    def test_zero_start_time_counts_as_none(self) -> None:
        zero = AlertmanagerAlert.model_validate(_alert("0001-01-01T00:00:00Z", "abc123"))
        assert alert_fingerprint(zero) == "abc123"

    def test_repeat_of_a_resolved_alert_is_a_duplicate(self, client: TestClient) -> None:
        """Alertmanager repeats a firing alert for hours; it is still the same alert."""
        alert = _alert(T1, "f-specter", deployment="frozen-specter")  # resolves by itself
        first = _post(client, alert)
        assert _status(client, first["created"][0]) == "resolved"

        assert _post(client, alert) == {"created": [], "skipped": 0, "duplicates": 1}

    def test_same_rule_firing_again_later_is_a_new_incident(self, client: TestClient) -> None:
        first = _post(client, _alert(T1, "f-specter", deployment="frozen-specter"))
        second = _post(client, _alert(T2, "f-specter", deployment="frozen-specter"))

        assert len(second["created"]) == 1
        assert second["created"] != first["created"]

    def test_repeat_of_a_rejected_alert_is_a_duplicate(self, client: TestClient) -> None:
        """A human said no; the same alert must not ask again."""
        alert = _alert(T1, "f-zombie", deployment="memory-zombie")
        first = _post(client, alert)
        client.post(
            f"/api/v1/incidents/{first['created'][0]}/decision",
            json={"approved": False, "approver": "Ada"},
        )
        assert _status(client, first["created"][0]) == "rejected"

        assert _post(client, alert)["duplicates"] == 1

    def test_repeat_of_a_failed_incident_is_investigated_again(
        self, client: TestClient, db_session: Session
    ) -> None:
        """Argus could not finish (say, the cluster was unreachable): try again."""
        db_session.add(
            Incident(
                pod_name="frozen-specter",
                namespace="default",
                deployment_name="frozen-specter",
                fingerprint=f"f-specter@{T1}",
                status=IncidentStatus.failed,
            )
        )
        db_session.commit()

        body = _post(client, _alert(T1, "f-specter", deployment="frozen-specter"))
        assert len(body["created"]) == 1
        assert body["duplicates"] == 0

    def test_without_a_start_time_a_closed_incident_does_not_block(
        self, client: TestClient
    ) -> None:
        """A repeat cannot be told from a new occurrence, so it is investigated."""
        alert = _alert(None, "f-specter", deployment="frozen-specter")
        _post(client, alert)
        assert len(_post(client, alert)["created"]) == 1

    def test_stored_fingerprint_identifies_the_occurrence(
        self, client: TestClient, db_session: Session
    ) -> None:
        _post(client, _alert(T1, "f-specter", deployment="frozen-specter"))
        (incident,) = db_session.exec(select(Incident)).all()
        assert incident.fingerprint == f"f-specter@{T1}"
        assert incident.source == IncidentSource.alertmanager


# ── One Deployment, one open incident ─────────────────────────────────────────


class TestSameDeployment:
    def test_second_alert_rule_for_the_same_deployment_is_absorbed(
        self, client: TestClient
    ) -> None:
        """An OOM-killed container also trips the crash-loop rule."""
        oom = _alert(T1, "f-oom", deployment="memory-zombie", alertname="ArgusContainerOOMKilled")
        loop = _alert(
            T1, "f-loop", deployment="memory-zombie", alertname="ArgusContainerCrashLooping"
        )
        first = _post(client, oom)
        assert _status(client, first["created"][0]) == "awaiting_approval"

        assert _post(client, loop) == {"created": [], "skipped": 0, "duplicates": 1}

    def test_two_rules_in_one_notification_are_one_incident(self, client: TestClient) -> None:
        oom = _alert(T1, "f-oom", deployment="memory-zombie", alertname="ArgusContainerOOMKilled")
        loop = _alert(
            T1, "f-loop", deployment="memory-zombie", alertname="ArgusContainerCrashLooping"
        )
        body = _post(client, oom, loop)
        assert (len(body["created"]), body["duplicates"]) == (1, 1)

    def test_pod_alert_and_deployment_alert_are_the_same_workload(self, client: TestClient) -> None:
        by_deployment = _alert(T1, "f-1", deployment="memory-zombie")
        by_pod = {
            "status": "firing",
            "labels": {"namespace": "default", "pod": "memory-zombie-6b474476c4-m7xqz"},
            "fingerprint": "f-2",
            "startsAt": T1,
        }
        _post(client, by_deployment)
        assert _post(client, by_pod)["duplicates"] == 1

    def test_replacement_pod_of_the_same_deployment_is_absorbed(self, client: TestClient) -> None:
        def pod_alert(name: str, fingerprint: str) -> dict[str, Any]:
            return {
                "status": "firing",
                "labels": {"namespace": "default", "pod": name},
                "fingerprint": fingerprint,
                "startsAt": T1,
            }

        first = _post(client, pod_alert("cursed-release-8c9d7f6b5-q4w2n", "f-1"))
        assert _status(client, first["created"][0]) == "awaiting_approval"
        assert _post(client, pod_alert("cursed-release-8c9d7f6b5-zx8kq", "f-2"))["duplicates"] == 1

    def test_open_manual_incident_absorbs_an_alert_for_the_same_app(
        self, client: TestClient
    ) -> None:
        summoned = client.post("/api/v1/incidents", json={"scenario": "oom"}).json()
        assert _status(client, summoned["id"]) == "awaiting_approval"

        assert _post(client, _alert(T1, "f-oom", deployment="memory-zombie"))["duplicates"] == 1

    def test_closed_incident_does_not_absorb_a_different_alert(self, client: TestClient) -> None:
        first = _post(client, _alert(T1, "f-1", deployment="frozen-specter"))
        assert _status(client, first["created"][0]) == "resolved"
        assert len(_post(client, _alert(T1, "f-2", deployment="frozen-specter"))["created"]) == 1

    def test_same_name_in_another_namespace_is_another_workload(
        self, make_client: ClientFactory
    ) -> None:
        both = make_client(watched_namespaces=["default", "staging"])
        first = _post(both, _alert(T1, "f-1", deployment="memory-zombie"))
        second = _post(both, _alert(T1, "f-2", deployment="memory-zombie", namespace="staging"))
        assert (len(first["created"]), len(second["created"])) == (1, 1)

    def test_other_deployments_are_not_affected(self, client: TestClient) -> None:
        _post(client, _alert(T1, "f-1", deployment="memory-zombie"))
        assert len(_post(client, _alert(T1, "f-2", deployment="cursed-release"))["created"]) == 1

    def test_incident_knows_its_deployment_from_the_start(
        self, client: TestClient, db_session: Session
    ) -> None:
        """Before any cluster read, from the pod name alone."""
        alert = {
            "status": "firing",
            "labels": {"namespace": "kube-system", "pod": "web-7d9f8b6c5d-x2k4q"},
        }
        watching = alert | {"labels": alert["labels"] | {"namespace": "default"}}
        body = _post(client, watching)
        incident = db_session.get(Incident, body["created"][0])
        assert incident is not None
        assert (incident.pod_name, incident.deployment_name) == ("web-7d9f8b6c5d-x2k4q", "web")


# ── Untrusted target names ────────────────────────────────────────────────────


class TestTargetNames:
    @pytest.mark.parametrize(
        "target",
        [
            "Bad_Name",
            "has space",
            "inner\nnewline",
            'quote"}',
            "x,involvedObject.kind=Secret",
            "UPPER",
            "x" * 300,
            "-leading-dash",
        ],
    )
    def test_target_that_cannot_be_an_object_name_is_skipped(
        self, client: TestClient, db_session: Session, target: str
    ) -> None:
        body = _post(client, _alert(deployment=target))
        assert body == {"created": [], "skipped": 1, "duplicates": 0}
        assert db_session.exec(select(Incident)).all() == []

    def test_valid_and_invalid_alerts_in_one_notification(self, client: TestClient) -> None:
        body = _post(client, _alert(deployment="Bad_Name"), _alert(deployment="good-name"))
        assert (len(body["created"]), body["skipped"]) == (1, 1)


# ── The application's clients are used ────────────────────────────────────────


class _CountingKubernetes(FakeKubernetesClient):
    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self.namespaces_listed: list[str] = []

    async def _list_pods(self, namespace: str) -> list[Any]:
        self.namespaces_listed.append(namespace)
        return await super()._list_pods(namespace)


class TestApplicationClients:
    def test_clients_are_built_at_startup(self, client: TestClient) -> None:
        clients = client.app.state.clients  # type: ignore[attr-defined]
        assert isinstance(clients, Clients)
        assert isinstance(clients.kubernetes, FakeKubernetesClient)

    def test_webhook_runs_use_the_application_clients(
        self, client: TestClient, tmp_settings: Settings
    ) -> None:
        counting = _CountingKubernetes(tmp_settings)
        client.app.state.clients = Clients(  # type: ignore[attr-defined]
            kubernetes=counting, metrics=FakeMetricsClient(tmp_settings)
        )
        _post(client, _alert(deployment="frozen-specter"))
        assert counting.namespaces_listed == ["default"]

    def test_manual_runs_and_resumed_runs_use_them_too(
        self, client: TestClient, tmp_settings: Settings
    ) -> None:
        counting = _CountingKubernetes(tmp_settings)
        client.app.state.clients = Clients(  # type: ignore[attr-defined]
            kubernetes=counting, metrics=FakeMetricsClient(tmp_settings)
        )
        summoned = client.post("/api/v1/incidents", json={"scenario": "oom"}).json()
        assert counting.namespaces_listed == ["default"]

        resp = client.post(
            f"/api/v1/incidents/{summoned['id']}/decision",
            json={"approved": True, "approver": "Ada"},
        )
        assert resp.status_code == 200
        assert _status(client, summoned["id"]) == "resolved"
