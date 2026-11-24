"""Phase 2 integration tests: real clients, recorded cluster, whole application.

Each journey goes through the real HTTP layer, the real agent graph and the
real SQLite checkpointer, with ``KUBERNETES_MODE=real``.  The only stand-ins
are at the very edge: the official Kubernetes API objects are replaced by the
recorded cluster in ``tests.kube_fixtures`` and Prometheus by an
``httpx.MockTransport``.  No test opens a network connection.

Journeys (roadmap Phase 2 exit criteria, on recorded data):
- memory-zombie: OOM-killed → real evidence → waits for approval → dry-run fix.
- cursed-release: image that cannot be pulled → rollback proposed.
- crash-wraith: crash loop → handed to a human (Phase 3; it was a restart before).
- frozen-specter (added in Phase 3): running but not responding → low-risk
  restart, dry run, although the alert is critical.
- One notification per broken pod gives exactly one incident per victim.
- Prometheus down, previous log unreadable, cluster unreachable, a target that
  is not a Deployment.
- With no cluster credentials the application refuses to start.
"""

from __future__ import annotations

from collections.abc import Callable, Generator
from typing import Any

import httpx
import pytest
import urllib3
from fastapi.testclient import TestClient
from kubernetes.config.config_exception import ConfigException
from sqlalchemy import Engine

from app.config import Settings
from app.integrations import kubernetes_real
from app.integrations.clients import Clients
from app.integrations.kubernetes import KubernetesConfigError
from app.integrations.kubernetes_real import RealKubernetesClient
from app.integrations.prometheus import PrometheusClient
from app.main import create_app
from tests import kube_fixtures as kf

WEBHOOK = "/api/v1/webhooks/alertmanager"
MIB = 1024 * 1024
STARTED = "2026-11-22T10:20:00.000Z"


class Cluster:
    """The recorded cluster plus a mock Prometheus, behind the real clients."""

    def __init__(self) -> None:
        self.core = kf.FakeCoreApi()
        self.apps = kf.FakeAppsApi()
        self.prometheus_down = False
        self.queries: list[str] = []

    def prometheus(self, request: httpx.Request) -> httpx.Response:
        if self.prometheus_down:
            raise httpx.ConnectError("connection refused")
        query = request.url.params["query"]
        self.queries.append(query)
        if "container_cpu_usage_seconds_total" in query:
            value = 4.5
        elif "container_memory_working_set_bytes" in query:
            value = 20 * MIB
        elif "kube_pod_container_resource_limits" in query:
            value = 64 * MIB
        else:
            value = 0.4
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {"result": [{"metric": {}, "value": [0, str(value)]}]},
            },
        )

    def clients(self, settings: Settings) -> Clients:
        return Clients(
            kubernetes=RealKubernetesClient(settings, core_api=self.core, apps_api=self.apps),
            metrics=PrometheusClient(settings, transport=httpx.MockTransport(self.prometheus)),
        )

    @property
    def api_calls(self) -> set[str]:
        return {name for name, _, _ in self.core.calls + self.apps.calls}


@pytest.fixture()
def cluster() -> Cluster:
    return Cluster()


@pytest.fixture()
def real_settings(tmp_settings: Settings) -> Settings:
    return tmp_settings.model_copy(
        update={
            "kubernetes_mode": "real",
            "watched_namespaces": [kf.NAMESPACE],
            "prometheus_url": "http://prometheus.test:9090",
            # These tests follow the alerts Alertmanager sends; the watcher's own
            # reads are tested in test_watcher.py.
            "watch_interval_seconds": 0,
        }
    )


@pytest.fixture()
def app_client(
    db_engine: Engine,
    real_settings: Settings,
    cluster: Cluster,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[TestClient, None, None]:
    """The application in real mode, reading the recorded cluster."""
    monkeypatch.setattr("app.main.build_clients", cluster.clients)
    with TestClient(create_app(real_settings)) as test_client:
        yield test_client


def _alert(alertname: str, pod: str, severity: str = "critical") -> dict[str, Any]:
    """An alert as the Argus rules in cluster/monitoring/ produce it."""
    return {
        "status": "firing",
        "labels": {
            "alertname": alertname,
            "namespace": kf.NAMESPACE,
            "pod": pod,
            "container": "app",
            "severity": severity,
        },
        "annotations": {"summary": f"{pod} needs attention"},
        "startsAt": STARTED,
        "endsAt": "0001-01-01T00:00:00Z",
        "fingerprint": f"{alertname}-{pod}",
    }


def _notify(client: TestClient, *alerts: dict[str, Any]) -> dict[str, Any]:
    resp = client.post(WEBHOOK, json={"version": "4", "status": "firing", "alerts": list(alerts)})
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    return body


def _incident(client: TestClient, incident_id: str) -> dict[str, Any]:
    body: dict[str, Any] = client.get(f"/api/v1/incidents/{incident_id}").json()
    return body


Investigate = Callable[..., dict[str, Any]]


@pytest.fixture()
def investigate(app_client: TestClient) -> Investigate:
    def _run(alertname: str, pod: str, severity: str = "critical") -> dict[str, Any]:
        (incident_id,) = _notify(app_client, _alert(alertname, pod, severity))["created"]
        return _incident(app_client, incident_id)

    return _run


# ── The three broken victims ──────────────────────────────────────────────────


def test_memory_zombie_gets_real_evidence_and_waits_for_approval(
    app_client: TestClient, investigate: Investigate, cluster: Cluster
) -> None:
    incident = investigate("ArgusContainerOOMKilled", kf.ZOMBIE_POD)

    assert incident["status"] == "awaiting_approval"
    assert incident["deploymentName"] == "memory-zombie"
    assert (incident["proposedAction"], incident["risk"]) == ("set_memory_limit", "medium")

    evidence = incident["evidence"]
    pod = evidence["pod"]
    assert pod["name"] == kf.ZOMBIE_POD
    assert (pod["phase"], pod["status"]) == ("Running", "CrashLoopBackOff")
    assert (pod["lastTerminationReason"], pod["lastExitCode"]) == ("OOMKilled", 137)
    assert pod["restartCount"] == 13
    assert pod["image"] == "python:3.11-alpine"
    assert evidence["deployment"]["containers"][0]["memoryLimit"] == "64Mi"
    assert "Loading catalogue into memory (96 MiB)" in evidence["logs"]
    assert evidence["logSource"] == "current"
    assert [e["reason"] for e in evidence["events"]] == ["Started", "BackOff"]
    assert evidence["metrics"] == {
        "cpuUsageMillicores": 4.5,
        "memoryUsageBytes": 20 * MIB,
        "memoryLimitBytes": 64 * MIB,
        "restartRatePerMinute": 0.4,
    }
    assert evidence["warnings"] == []

    diagnosis = incident["diagnosis"]
    assert diagnosis["category"] == "oom"
    assert diagnosis["evidenceRefs"] == [
        "last termination reason: OOMKilled",
        "memory limit of container app: 64Mi",
    ]
    # Phase 3: one fix at most doubles the limit.
    assert diagnosis["proposedActions"][0]["parameters"] == {
        "container": "app",
        "memory_limit": "128Mi",
    }

    # Prometheus was asked about this pod and no other.
    assert all(f'pod=~"{kf.ZOMBIE_POD}"' in query for query in cluster.queries)

    # Approving applies nothing for real: DRY_RUN is true.
    decided = app_client.post(
        f"/api/v1/incidents/{incident['id']}/decision", json={"approved": True, "approver": "Ada"}
    )
    assert decided.status_code == 200
    final = _incident(app_client, incident["id"])
    assert final["status"] == "resolved"
    assert "would set_memory_limit memory-zombie in crypt" in final["report"]


def test_cursed_release_proposes_a_rollback_to_the_revision_that_ran(
    investigate: Investigate, cluster: Cluster
) -> None:
    incident = investigate("ArgusContainerImagePullFailed", kf.CURSED_BROKEN_POD, "warning")

    assert incident["status"] == "awaiting_approval"
    assert incident["severity"] == "medium"
    assert incident["deploymentName"] == "cursed-release"
    assert (incident["proposedAction"], incident["risk"]) == ("rollback_deployment", "medium")

    evidence = incident["evidence"]
    assert (evidence["pod"]["phase"], evidence["pod"]["status"]) == ("Pending", "ImagePullBackOff")
    assert evidence["pod"]["image"] == "busybox:2.0-cursed"
    assert "busybox:2.0-cursed" in evidence["pod"]["waitingMessage"]
    assert (evidence["logs"], evidence["logSource"]) == ("", "none")
    assert evidence["warnings"] == [
        "The container has not started (ImagePullBackOff), so it has no log."
    ]
    assert [
        (r["revision"], r["images"], r["readyReplicas"])
        for r in evidence["deployment"]["revisions"]
    ] == [
        (2, ["busybox:2.0-cursed"], 0),
        (1, ["busybox:1.36"], 1),
    ]
    assert "Error: ImagePullBackOff" in [e["message"] for e in evidence["events"]]

    refs = incident["diagnosis"]["evidenceRefs"]
    assert refs[0] == "pod status: ImagePullBackOff (image busybox:2.0-cursed)"
    assert refs[-1] == "previous revision 1: image busybox:1.36, 1 ready replica(s)"

    # A container that never started is not asked for a log.
    assert cluster.core.called("read_namespaced_pod_log") == []


def test_crash_wraith_is_handed_to_a_human(investigate: Investigate) -> None:
    """Phase 3: it exits with code 1 by itself; a restart cannot help."""
    incident = investigate("ArgusContainerCrashLooping", kf.WRAITH_POD)

    assert incident["status"] == "escalated"
    assert incident["deploymentName"] == "crash-wraith"
    assert (incident["proposedAction"], incident["risk"]) == (None, None)
    assert incident["diagnosis"]["escalationReason"].startswith(
        "crash-wraith exits by itself with code 1; a restart cannot help."
    )
    assert incident["evidence"]["pod"]["lastExitCode"] == 1
    assert "FATAL Unrecoverable startup error" in incident["evidence"]["logs"]
    assert incident["diagnosis"]["evidenceRefs"] == [
        "pod status: CrashLoopBackOff (13 restarts)",
        "event BackOff x42",
        "last exit code: 1",
    ]
    assert "would restart_deployment" not in incident["report"]
    assert "## Why Argus did not act" in incident["report"]


def test_frozen_specter_is_restarted_in_dry_run(investigate: Investigate, cluster: Cluster) -> None:
    """A stopped process.  The alert is critical, the fix is low risk, and the
    severity does not stand between the two: no human is asked."""
    incident = investigate("ArgusContainerNotResponding", kf.SPECTER_POD)

    assert incident["status"] == "resolved"
    assert incident["severity"] == "critical"
    assert incident["decision"] is None
    assert incident["deploymentName"] == "frozen-specter"
    assert (incident["proposedAction"], incident["risk"]) == ("restart_deployment", "low")

    evidence = incident["evidence"]
    pod = evidence["pod"]
    assert (pod["phase"], pod["status"]) == ("Running", "Running")
    assert (pod["ready"], pod["restartCount"], pod["lastTerminationReason"]) == (False, 0, None)
    assert evidence["logs"].endswith("(the specter stops answering)")
    assert evidence["logSource"] == "current"
    assert evidence["deployment"]["readyReplicas"] == 0

    diagnosis = incident["diagnosis"]
    assert diagnosis["category"] == "not_responding"
    assert diagnosis["evidenceRefs"] == [
        "pod status: Running, not ready (0 restarts)",
        f"event Unhealthy x31: {kf.READINESS_PROBE_MESSAGE}",
    ]
    assert "would restart_deployment frozen-specter in crypt" in incident["report"]

    # The container never restarted, so there is no earlier run to read a log from.
    log_reads = cluster.core.called("read_namespaced_pod_log")
    assert log_reads and not any(call.get("previous") for call in log_reads)


def test_one_notification_per_broken_pod_gives_one_incident_per_victim(
    app_client: TestClient, cluster: Cluster
) -> None:
    """What Alertmanager sends after `make victims-up`, including the second rule
    that an OOM-killed container trips."""
    zombie = _notify(
        app_client,
        _alert("ArgusContainerOOMKilled", kf.ZOMBIE_POD),
        _alert("ArgusContainerCrashLooping", kf.ZOMBIE_POD),
    )
    wraith = _notify(app_client, _alert("ArgusContainerCrashLooping", kf.WRAITH_POD))
    cursed = _notify(
        app_client, _alert("ArgusContainerImagePullFailed", kf.CURSED_BROKEN_POD, "warning")
    )
    specter = _notify(app_client, _alert("ArgusContainerNotResponding", kf.SPECTER_POD))
    repeat = _notify(app_client, _alert("ArgusContainerCrashLooping", kf.WRAITH_POD))

    assert (len(zombie["created"]), zombie["duplicates"]) == (1, 1)
    assert (len(wraith["created"]), len(cursed["created"])) == (1, 1)
    assert len(specter["created"]) == 1
    assert repeat == {"created": [], "skipped": 0, "duplicates": 1}

    incidents = app_client.get("/api/v1/incidents").json()
    assert sorted((i["deploymentName"], i["status"]) for i in incidents) == [
        ("crash-wraith", "escalated"),
        ("cursed-release", "awaiting_approval"),
        ("frozen-specter", "resolved"),
        ("memory-zombie", "awaiting_approval"),
    ]
    for incident in incidents:
        assert incident["evidence"]["pod"] is not None
        assert incident["evidence"]["events"]
        assert incident["evidence"]["deployment"] is not None

    # Only reads reached the cluster.
    assert cluster.api_calls <= {
        "list_namespaced_pod",
        "read_namespaced_pod_log",
        "list_namespaced_event",
        "read_namespaced_deployment",
        "list_namespaced_replica_set",
    }


# ── Partial failures ──────────────────────────────────────────────────────────


def test_prometheus_down_does_not_stop_the_investigation(
    investigate: Investigate, cluster: Cluster
) -> None:
    cluster.prometheus_down = True
    incident = investigate("ArgusContainerOOMKilled", kf.ZOMBIE_POD)

    assert incident["status"] == "awaiting_approval"
    assert incident["evidence"]["metrics"] is None
    assert incident["evidence"]["pod"]["lastTerminationReason"] == "OOMKilled"
    (warning,) = incident["evidence"]["warnings"]
    assert warning.startswith("Prometheus is unavailable")


def test_unreadable_previous_log_falls_back_to_the_current_one(
    investigate: Investigate, cluster: Cluster
) -> None:
    """Seen on kind: the container is running again, and the log of the run that
    crashed can no longer be retrieved."""
    cluster.core.pods = [
        kf.pod(
            kf.WRAITH_POD,
            "crash-wraith",
            statuses=[
                kf.container_status(kf.running(), restarts=13, last_state=kf.terminated("Error", 1))
            ],
        )
    ]
    cluster.core.previous_logs[kf.WRAITH_POD] = kf.api_error(
        500, "unable to retrieve container logs for containerd://0dc3fdb796f1"
    )
    incident = investigate("ArgusContainerCrashLooping", kf.WRAITH_POD)

    evidence = incident["evidence"]
    assert incident["status"] == "escalated"
    assert "FATAL Unrecoverable startup error" in evidence["logs"]
    assert evidence["logSource"] == "current"
    assert evidence["warnings"] == [
        "The log of the container run that crashed could not be read; "
        "the log shown is from the current run."
    ]
    previous_flags = [c["previous"] for c in cluster.core.called("read_namespaced_pod_log")]
    assert previous_flags == [True, False]


def test_unreachable_cluster_fails_the_incident_and_the_next_repeat_tries_again(
    app_client: TestClient, investigate: Investigate, cluster: Cluster
) -> None:
    refused = urllib3.exceptions.NewConnectionError(None, "connection refused")  # type: ignore[arg-type]
    cluster.core.failure = urllib3.exceptions.MaxRetryError(None, "/api/v1", refused)  # type: ignore[arg-type]
    incident = investigate("ArgusContainerOOMKilled", kf.ZOMBIE_POD)

    assert incident["status"] == "failed"
    assert incident["evidence"] is None
    assert "the cluster could not be reached" in incident["report"]
    assert "No change was made to the cluster." in incident["report"]

    # The cluster is back; Alertmanager repeats the very same alert.
    cluster.core.failure = None
    retried = _notify(app_client, _alert("ArgusContainerOOMKilled", kf.ZOMBIE_POD))
    assert len(retried["created"]) == 1
    assert _incident(app_client, retried["created"][0])["status"] == "awaiting_approval"


def test_target_that_is_not_a_deployment_gets_no_fix(
    investigate: Investigate, cluster: Cluster
) -> None:
    """A crash-looping StatefulSet pod: diagnosed, but Argus only changes Deployments."""
    cluster.core.pods = [
        kf.pod(
            "ledger-0",
            "ledger",
            owner_name="",
            statuses=[
                kf.container_status(
                    kf.waiting("CrashLoopBackOff"), restarts=4, last_state=kf.terminated("Error", 1)
                )
            ],
        )
    ]
    cluster.core.logs["ledger-0"] = "panic: cannot open ledger\n"
    cluster.core.events = [
        kf.event("ledger-0", "BackOff", "Back-off restarting failed container", type_="Warning")
    ]
    incident = investigate("ArgusContainerCrashLooping", "ledger-0")

    # Phase 3: a target Argus cannot change is handed to a human.
    assert incident["status"] == "escalated"
    assert incident["diagnosis"]["escalate"] is True
    assert incident["diagnosis"]["escalationReason"] == (
        "The target is not a Deployment, and Argus only changes Deployments."
    )
    assert incident["proposedAction"] is None
    assert incident["diagnosis"]["category"] == "crash_loop"
    assert incident["evidence"]["deployment"] is None
    assert incident["deploymentName"] == "ledger"  # from the pod's app label
    assert incident["evidence"]["warnings"] == [
        "No Deployment named 'ledger' exists in namespace 'crypt'. "
        "Argus only changes Deployments, so no fix can be proposed."
    ]
    assert "the target is not a Deployment" in incident["report"]


def test_alert_for_an_unwatched_namespace_never_reaches_the_cluster(
    app_client: TestClient, cluster: Cluster
) -> None:
    alert = _alert("ArgusContainerCrashLooping", "coredns-5d78c9869d-abcde")
    alert["labels"]["namespace"] = "kube-system"

    assert _notify(app_client, alert) == {"created": [], "skipped": 1, "duplicates": 0}
    assert cluster.core.calls == []
    assert cluster.apps.calls == []
    assert cluster.queries == []


# ── Application start ─────────────────────────────────────────────────────────


def test_health_reports_the_mode(app_client: TestClient) -> None:
    body = app_client.get("/api/v1/health").json()
    assert (body["kubernetesMode"], body["dryRun"], body["watchedNamespaces"]) == (
        "real",
        True,
        ["crypt"],
    )


def test_application_refuses_to_start_without_cluster_credentials(
    db_engine: Engine, real_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _none(**_: Any) -> None:
        raise ConfigException("no configuration found")

    monkeypatch.setattr(kubernetes_real.k8s_config, "load_incluster_config", _none)
    monkeypatch.setattr(kubernetes_real.k8s_config, "load_kube_config", _none)

    with (
        pytest.raises(KubernetesConfigError, match="no cluster credentials"),
        TestClient(create_app(real_settings)),
    ):
        pass  # pragma: no cover - startup must fail before this line


def test_fake_mode_starts_without_any_cluster(client: TestClient) -> None:
    """The default: no credentials are looked for at all."""
    assert client.get("/api/v1/health").json()["kubernetesMode"] == "fake"
