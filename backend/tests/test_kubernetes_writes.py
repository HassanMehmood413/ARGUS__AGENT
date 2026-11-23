"""Tests for the Kubernetes writes (Phase 4, P4-T01).

The real client patches the recorded cluster in ``tests.kube_fixtures``, whose
stand-in for ``AppsV1Api`` applies each patch the way the API server does and
answers with the patched Deployment.  No test opens a network connection.

Covers:
- read_snapshot: the live Deployment, as JSON in camelCase; None when it is
  missing or its name is invalid.
- The four patches: exactly the body of the design, the content type always
  named, the field manager ``argus-agent``, strict field validation, the
  request timeout, and the snapshot after.
- A rollback puts back the pod template of the revision, without its
  ``pod-template-hash`` label, from the Deployment's own ReplicaSets only; a
  revision that is gone raises RevisionNotFoundError and nothing is written.
- A rejected write raises KubernetesApiError with the status; a write without
  an answer raises WriteOutcomeUnknownError.
- The guards: the namespace first, then DRY_RUN, then the arguments; none of
  them lets a call reach the cluster.
- The fake client cannot write.
- snapshot_changes lists the changed spec fields, field by field.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import urllib3
from kubernetes.client.exceptions import ApiException

from app.config import Settings
from app.integrations.kubernetes import (
    FIELD_MANAGER,
    RESTARTED_AT_ANNOTATION,
    ContainerSnapshot,
    DeploymentSnapshot,
    DryRunError,
    FieldChange,
    KubernetesApiError,
    KubernetesClient,
    KubernetesTimeoutError,
    NamespaceNotWatchedError,
    ReadOnlyClusterError,
    RevisionNotFoundError,
    WriteOutcomeUnknownError,
    snapshot_changes,
)
from app.integrations.kubernetes_fake import FakeKubernetesClient
from app.integrations.kubernetes_real import RealKubernetesClient
from tests import kube_fixtures as kf

WATCHED = ["crypt"]
PATCH = "patch_namespaced_deployment"


def _client(
    apps: kf.FakeAppsApi | None = None, **overrides: Any
) -> tuple[RealKubernetesClient, kf.FakeAppsApi]:
    apps = apps or kf.FakeAppsApi()
    values: dict[str, Any] = {
        "kubernetes_mode": "real",
        "dry_run": False,
        "watched_namespaces": WATCHED,
        **overrides,
    }
    client = RealKubernetesClient(Settings(**values), core_api=kf.FakeCoreApi(), apps_api=apps)
    return client, apps


Write = Callable[[KubernetesClient], Awaitable[DeploymentSnapshot]]

WRITES: dict[str, Write] = {
    "restart_deployment": lambda c: c.restart_deployment("frozen-specter", "crypt"),
    "rollback_deployment": lambda c: c.rollback_deployment("cursed-release", "crypt", 1),
    "scale_deployment": lambda c: c.scale_deployment("healthy-ghost", "crypt", 2),
    "set_memory_limit": lambda c: c.set_memory_limit("memory-zombie", "crypt", "app", "128Mi"),
}
"""One valid call of each write, on the victim it is meant for."""


# ── read_snapshot ─────────────────────────────────────────────────────────────


class TestReadSnapshot:
    @pytest.mark.anyio
    async def test_the_live_deployment(self) -> None:
        client, apps = _client()
        snapshot = await client.read_snapshot("memory-zombie", "crypt")

        assert snapshot is not None
        assert (snapshot.name, snapshot.namespace, snapshot.revision) == (
            "memory-zombie",
            "crypt",
            1,
        )
        assert (snapshot.generation, snapshot.observed_generation) == (1, 1)
        assert (
            snapshot.replicas,
            snapshot.ready_replicas,
            snapshot.updated_replicas,
            snapshot.available_replicas,
        ) == (1, 0, 1, 0)
        assert snapshot.restarted_at is None
        assert snapshot.container("app") == ContainerSnapshot(
            name="app",
            image="python:3.11-alpine",
            memory_limit="64Mi",
            memory_request="32Mi",
            cpu_request="10m",
        )
        assert snapshot.container("sidecar") is None
        assert [call for call, _, _ in apps.calls] == ["read_namespaced_deployment"]

    @pytest.mark.anyio
    async def test_a_missing_deployment_is_none(self) -> None:
        client, _ = _client()
        assert await client.read_snapshot("no-such-app", "crypt") is None

    @pytest.mark.anyio
    async def test_an_invalid_name_is_none_without_a_call(self) -> None:
        client, apps = _client()
        assert await client.read_snapshot("Not A Name", "crypt") is None
        assert apps.calls == []

    @pytest.mark.anyio
    async def test_it_is_a_read_so_a_dry_run_may_do_it(self) -> None:
        client, _ = _client(dry_run=True)
        assert await client.read_snapshot("memory-zombie", "crypt") is not None

    @pytest.mark.anyio
    async def test_the_namespace_guard_comes_first(self) -> None:
        client, apps = _client()
        with pytest.raises(NamespaceNotWatchedError):
            await client.read_snapshot("memory-zombie", "default")
        assert apps.calls == []

    @pytest.mark.anyio
    async def test_in_json_it_is_camel_case(self) -> None:
        client, _ = _client()
        snapshot = await client.read_snapshot("memory-zombie", "crypt")
        assert snapshot is not None

        data = snapshot.model_dump(mode="json", by_alias=True)
        assert {"observedGeneration", "availableReplicas", "restartedAt"} <= set(data)
        assert data["containers"][0]["memoryLimit"] == "64Mi"


# ── The four patches ──────────────────────────────────────────────────────────


class TestRestart:
    @pytest.mark.anyio
    async def test_stamps_the_pod_template_and_nothing_else(self) -> None:
        client, apps = _client()
        before = await client.read_snapshot("frozen-specter", "crypt")

        after = await client.restart_deployment("frozen-specter", "crypt")

        (body,) = apps.bodies()
        stamp = body["spec"]["template"]["metadata"]["annotations"][RESTARTED_AT_ANNOTATION]
        assert body == {
            "spec": {"template": {"metadata": {"annotations": {RESTARTED_AT_ANNOTATION: stamp}}}}
        }
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", stamp)
        sent = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        assert abs(sent - datetime.now(UTC)) < timedelta(minutes=1)

        assert after.restarted_at == stamp
        assert after.generation == 2
        assert before is not None and after.containers == before.containers
        assert after.replicas == before.replicas

    @pytest.mark.anyio
    async def test_keeps_the_other_annotations_of_the_template(self) -> None:
        apps = kf.FakeAppsApi()
        apps.deployment_named("frozen-specter").spec.template.metadata.annotations = {
            "team": "graveyard"
        }
        client, _ = _client(apps)

        await client.restart_deployment("frozen-specter", "crypt")

        annotations = apps.deployment_named("frozen-specter").spec.template.metadata.annotations
        assert annotations["team"] == "graveyard"
        assert RESTARTED_AT_ANNOTATION in annotations


class TestScale:
    @pytest.mark.anyio
    async def test_sets_the_replica_count(self) -> None:
        client, apps = _client()

        after = await client.scale_deployment("healthy-ghost", "crypt", 2)

        assert apps.bodies() == [{"spec": {"replicas": 2}}]
        assert after.replicas == 2
        # The status is the controller's: it changes later, not with the patch.
        assert (after.ready_replicas, after.observed_generation, after.generation) == (1, 1, 2)


class TestSetMemoryLimit:
    @pytest.mark.anyio
    async def test_changes_only_the_memory_limit_of_the_container(self) -> None:
        client, apps = _client()

        after = await client.set_memory_limit("memory-zombie", "crypt", "app", "128Mi")

        assert apps.bodies() == [
            {
                "spec": {
                    "template": {
                        "spec": {
                            "containers": [
                                {"name": "app", "resources": {"limits": {"memory": "128Mi"}}}
                            ]
                        }
                    }
                }
            }
        ]
        assert after.container("app") == ContainerSnapshot(
            name="app",
            image="python:3.11-alpine",
            memory_limit="128Mi",
            memory_request="32Mi",
            cpu_request="10m",
        )

    @pytest.mark.anyio
    async def test_other_containers_are_left_alone(self) -> None:
        containers = [
            kf.container(memory_limit="64Mi"),
            kf.container(name="sidecar", image="envoy:1.30", memory_limit="256Mi"),
        ]
        apps = kf.FakeAppsApi(deployments=[kf.deployment("web", containers=containers)])
        client, _ = _client(apps)

        after = await client.set_memory_limit("web", "crypt", "app", "128Mi")

        assert [(c.name, c.image, c.memory_limit) for c in after.containers] == [
            ("app", "busybox:1.36", "128Mi"),
            ("sidecar", "envoy:1.30", "256Mi"),
        ]


class TestRollback:
    @pytest.mark.anyio
    async def test_puts_back_the_template_of_the_revision(self) -> None:
        client, apps = _client()
        healthy = next(
            rs for rs in apps.replica_sets if rs.metadata.name == "cursed-release-78f65f8f47"
        )

        after = await client.rollback_deployment("cursed-release", "crypt", 1)

        ((operation,),) = apps.bodies()
        assert (operation["op"], operation["path"]) == ("replace", "/spec/template")
        template = operation["value"]
        assert template["metadata"]["labels"] == {"app": "cursed-release"}
        assert template["spec"] == kf.as_json(healthy.spec.template)["spec"]
        (app,) = after.containers
        assert app.image == "busybox:1.36"
        # The ReplicaSet itself is not touched: it keeps its hash label.
        assert healthy.spec.template.metadata.labels["pod-template-hash"] == "78f65f8f47"

    @pytest.mark.anyio
    async def test_a_revision_that_is_gone_writes_nothing(self) -> None:
        client, apps = _client()
        with pytest.raises(RevisionNotFoundError, match="no revision 7"):
            await client.rollback_deployment("cursed-release", "crypt", 7)
        assert apps.bodies() == []

    @pytest.mark.anyio
    async def test_only_the_deployments_own_revisions_count(self) -> None:
        """Revision 1 of another Deployment is not revision 1 of this one."""
        apps = kf.FakeAppsApi(
            replica_sets=[
                kf.replica_set("cursed-release-65cc7879c5", "cursed-release", revision=2),
                kf.replica_set("healthy-ghost-775fb9784d", "healthy-ghost", revision=1),
            ]
        )
        client, _ = _client(apps)
        with pytest.raises(RevisionNotFoundError):
            await client.rollback_deployment("cursed-release", "crypt", 1)
        assert apps.bodies() == []

    @pytest.mark.anyio
    @pytest.mark.parametrize("revision", [0, -1, True])
    async def test_the_revision_is_a_number_from_1(self, revision: Any) -> None:
        client, apps = _client()
        with pytest.raises(ValueError, match="revision must be 1 or more"):
            await client.rollback_deployment("cursed-release", "crypt", revision)
        assert apps.calls == []


# ── What every write does ─────────────────────────────────────────────────────


class TestEveryWrite:
    @pytest.mark.anyio
    @pytest.mark.parametrize("action", sorted(WRITES))
    async def test_names_its_content_type_and_its_field_manager(self, action: str) -> None:
        client, apps = _client(kubernetes_timeout_seconds=7)
        await WRITES[action](client)

        (kwargs,) = apps.called(PATCH)
        expected = kf.JSON_PATCH if action == "rollback_deployment" else kf.STRATEGIC_MERGE_PATCH
        assert kwargs["_content_type"] == expected
        assert kwargs["field_manager"] == FIELD_MANAGER == "argus-agent"
        assert kwargs["field_validation"] == "Strict"
        assert kwargs["_request_timeout"] == 7.0

    @pytest.mark.anyio
    async def test_without_its_content_type_a_merge_patch_is_rejected(self) -> None:
        """Why the content type is always named: the client's default is JSON patch."""
        apps = kf.FakeAppsApi()
        with pytest.raises(ApiException, match="Bad Request") as raised:
            apps.patch_namespaced_deployment("healthy-ghost", "crypt", {"spec": {"replicas": 2}})
        assert "cannot unmarshal object" in str(raised.value.body)

    @pytest.mark.anyio
    @pytest.mark.parametrize("action", sorted(WRITES))
    async def test_a_rejected_write_raises_with_the_status(self, action: str) -> None:
        apps = kf.FakeAppsApi()
        apps.failing_calls[PATCH] = kf.api_error(
            422, 'Deployment.apps "x" is invalid: spec.template: Invalid value'
        )
        client, _ = _client(apps)
        with pytest.raises(KubernetesApiError, match="is invalid") as raised:
            await WRITES[action](client)
        assert raised.value.status == 422

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        "failure",
        [
            urllib3.exceptions.ReadTimeoutError(None, "/apis", "read timed out"),  # type: ignore[arg-type]
            urllib3.exceptions.ProtocolError("Connection aborted."),
        ],
        ids=["timeout", "connection-lost"],
    )
    async def test_a_write_without_an_answer_has_an_unknown_outcome(
        self, failure: Exception
    ) -> None:
        apps = kf.FakeAppsApi()
        apps.failing_calls[PATCH] = failure
        client, _ = _client(apps)
        with pytest.raises(WriteOutcomeUnknownError, match="may or may not have been made"):
            await client.set_memory_limit("memory-zombie", "crypt", "app", "128Mi")

    @pytest.mark.anyio
    async def test_a_failed_read_before_a_rollback_is_not_an_unknown_outcome(self) -> None:
        """Nothing was sent: the ReplicaSets could not be listed."""
        apps = kf.FakeAppsApi()
        apps.failing_calls["list_namespaced_replica_set"] = urllib3.exceptions.ReadTimeoutError(
            None,  # type: ignore[arg-type]
            "/apis",
            "read timed out",
        )
        client, _ = _client(apps)
        with pytest.raises(KubernetesTimeoutError) as raised:
            await client.rollback_deployment("cursed-release", "crypt", 1)
        assert not isinstance(raised.value, WriteOutcomeUnknownError)
        assert apps.bodies() == []

    @pytest.mark.anyio
    @pytest.mark.parametrize("action", sorted(WRITES))
    async def test_dry_run_stops_every_write_before_the_cluster(self, action: str) -> None:
        client, apps = _client(dry_run=True)
        with pytest.raises(DryRunError, match=action):
            await WRITES[action](client)
        assert apps.calls == []

    @pytest.mark.anyio
    async def test_the_namespace_guard_comes_before_the_dry_run_backstop(self) -> None:
        client, apps = _client(dry_run=True)
        with pytest.raises(NamespaceNotWatchedError):
            await client.scale_deployment("healthy-ghost", "kube-system", 2)
        assert apps.calls == []

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        "call",
        [
            lambda c: c.restart_deployment("Not A Name", "crypt"),
            lambda c: c.scale_deployment("healthy-ghost", "crypt", -1),
            lambda c: c.set_memory_limit("memory-zombie", "crypt", "", "128Mi"),
            lambda c: c.set_memory_limit("memory-zombie", "crypt", "app", "lots"),
            lambda c: c.set_memory_limit("memory-zombie", "crypt", "app", "0"),
        ],
        ids=["name", "replicas", "container", "quantity", "zero"],
    )
    async def test_arguments_no_fix_can_have_are_refused_before_the_cluster(
        self, call: Write
    ) -> None:
        client, apps = _client()
        with pytest.raises(ValueError):
            await call(client)
        assert apps.calls == []


# ── The fake client ───────────────────────────────────────────────────────────


class TestFakeClient:
    @pytest.mark.anyio
    @pytest.mark.parametrize("action", sorted(WRITES))
    async def test_it_cannot_change_a_cluster(self, action: str) -> None:
        fake = FakeKubernetesClient(Settings(dry_run=False, watched_namespaces=WATCHED))
        with pytest.raises(ReadOnlyClusterError, match="cannot change a cluster") as raised:
            await WRITES[action](fake)
        assert raised.value.action == action
        assert "KUBERNETES_MODE=real" in str(raised.value)

    @pytest.mark.anyio
    async def test_its_dry_run_backstop_still_comes_first(self) -> None:
        fake = FakeKubernetesClient(Settings(dry_run=True, watched_namespaces=WATCHED))
        with pytest.raises(DryRunError):
            await fake.restart_deployment("frozen-specter", "crypt")

    @pytest.mark.anyio
    async def test_it_can_read_a_snapshot(self) -> None:
        fake = FakeKubernetesClient(Settings(watched_namespaces=WATCHED))
        snapshot = await fake.read_snapshot("memory-zombie", "crypt")
        assert snapshot is not None
        assert snapshot.container("app") is not None
        assert snapshot.container("app").memory_limit == "64Mi"  # type: ignore[union-attr]


# ── snapshot_changes ──────────────────────────────────────────────────────────


def _snapshot(**overrides: Any) -> DeploymentSnapshot:
    values: dict[str, Any] = {
        "name": "memory-zombie",
        "namespace": "crypt",
        "revision": 1,
        "generation": 1,
        "observed_generation": 1,
        "replicas": 1,
        "ready_replicas": 0,
        "updated_replicas": 1,
        "available_replicas": 0,
        "containers": [
            ContainerSnapshot(
                name="app", image="python:3.11-alpine", memory_limit="64Mi", memory_request="32Mi"
            )
        ],
    }
    values.update(overrides)
    return DeploymentSnapshot(**values)


def _container(**overrides: Any) -> ContainerSnapshot:
    values: dict[str, Any] = {
        "name": "app",
        "image": "python:3.11-alpine",
        "memory_limit": "64Mi",
        "memory_request": "32Mi",
    }
    values.update(overrides)
    return ContainerSnapshot(**values)


class TestSnapshotChanges:
    def test_nothing_changed(self) -> None:
        assert snapshot_changes(_snapshot(), _snapshot()) == []

    def test_without_both_snapshots_there_is_nothing_to_compare(self) -> None:
        assert snapshot_changes(None, _snapshot()) == []
        assert snapshot_changes(_snapshot(), None) == []

    def test_the_memory_limit(self) -> None:
        after = _snapshot(containers=[_container(memory_limit="128Mi")])
        assert snapshot_changes(_snapshot(), after) == [
            FieldChange(field="container app memory limit", before="64Mi", after="128Mi")
        ]

    def test_replicas_and_restart(self) -> None:
        after = _snapshot(replicas=2, restarted_at="2026-11-23T10:42:00Z")
        assert snapshot_changes(_snapshot(), after) == [
            FieldChange(field="replicas", before="1", after="2"),
            FieldChange(field="restarted at", before=None, after="2026-11-23T10:42:00Z"),
        ]

    def test_image_and_cpu(self) -> None:
        after = _snapshot(containers=[_container(image="python:3.12-alpine", cpu_limit="500m")])
        assert snapshot_changes(_snapshot(), after) == [
            FieldChange(
                field="container app image", before="python:3.11-alpine", after="python:3.12-alpine"
            ),
            FieldChange(field="container app CPU limit", before=None, after="500m"),
        ]

    def test_a_container_added_or_removed_is_named_by_its_image(self) -> None:
        sidecar = _container(name="sidecar", image="envoy:1.30")
        with_sidecar = _snapshot(containers=[_container(), sidecar])
        assert snapshot_changes(_snapshot(), with_sidecar) == [
            FieldChange(field="container sidecar", before=None, after="envoy:1.30")
        ]
        assert snapshot_changes(with_sidecar, _snapshot()) == [
            FieldChange(field="container sidecar", before="envoy:1.30", after=None)
        ]

    def test_the_status_and_the_revision_are_left_to_the_verification(self) -> None:
        after = _snapshot(
            revision=3,
            generation=2,
            observed_generation=2,
            ready_replicas=1,
            updated_replicas=1,
            available_replicas=1,
        )
        assert snapshot_changes(_snapshot(), after) == []
