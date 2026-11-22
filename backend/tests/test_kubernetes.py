"""Tests for app.integrations.kubernetes.

Covers:
- Read methods return fake data for watched namespaces.
- Namespace guard blocks reads for any namespace outside WATCHED_NAMESPACES.
- Namespace guard blocks writes for any namespace outside WATCHED_NAMESPACES.
- Write stubs raise DryRunError (last-resort backstop) when DRY_RUN=true.
- Write stubs succeed (return a dict) when DRY_RUN=false and namespace is watched.

Hypothesis property test:
- For ANY namespace string not in WATCHED_NAMESPACES, every read method and
  every write method raises NamespaceNotWatchedError before doing anything else.

These tests do not touch the database.
"""

from __future__ import annotations

import pytest
from hypothesis import given, settings as h_settings
from hypothesis import strategies as st

from app.config import Settings
from app.integrations.kubernetes import (
    DryRunError,
    KubernetesClient,
    NamespaceNotWatchedError,
    PodEvent,
    PodInfo,
)

# ── Fixtures ──────────────────────────────────────────────────────────────────

WATCHED = ["default", "staging"]


@pytest.fixture()
def client_dry() -> KubernetesClient:
    """Client with DRY_RUN=true watching 'default' and 'staging'."""
    return KubernetesClient(Settings(dry_run=True, watched_namespaces=WATCHED))


@pytest.fixture()
def client_live() -> KubernetesClient:
    """Client with DRY_RUN=false watching 'default' and 'staging'."""
    return KubernetesClient(Settings(dry_run=False, watched_namespaces=WATCHED))


# ── Read methods — happy path ─────────────────────────────────────────────────


class TestReadMethods:
    @pytest.mark.anyio
    async def test_list_pods_returns_pod_info(self, client_dry: KubernetesClient) -> None:
        pods = await client_dry.list_pods("default")
        assert len(pods) >= 1
        assert all(isinstance(p, PodInfo) for p in pods)

    @pytest.mark.anyio
    async def test_list_pods_fake_pod_name(self, client_dry: KubernetesClient) -> None:
        pods = await client_dry.list_pods("default")
        names = [p.name for p in pods]
        assert "ghost-app-xyz" in names

    @pytest.mark.anyio
    async def test_list_pods_crash_loop_phase(self, client_dry: KubernetesClient) -> None:
        pods = await client_dry.list_pods("default")
        ghost = next(p for p in pods if p.name == "ghost-app-xyz")
        assert ghost.phase == "CrashLoopBackOff"

    @pytest.mark.anyio
    async def test_get_pod_logs_returns_string(self, client_dry: KubernetesClient) -> None:
        logs = await client_dry.get_pod_logs("ghost-app-xyz", "default")
        assert isinstance(logs, str)
        assert len(logs) > 0

    @pytest.mark.anyio
    async def test_get_pod_logs_contains_error(self, client_dry: KubernetesClient) -> None:
        logs = await client_dry.get_pod_logs("ghost-app-xyz", "default")
        assert "ERROR" in logs or "FATAL" in logs

    @pytest.mark.anyio
    async def test_get_events_returns_list(self, client_dry: KubernetesClient) -> None:
        events = await client_dry.get_events("default")
        assert isinstance(events, list)
        assert len(events) >= 1
        assert all(isinstance(e, PodEvent) for e in events)

    @pytest.mark.anyio
    async def test_get_events_contains_warning(self, client_dry: KubernetesClient) -> None:
        events = await client_dry.get_events("default")
        types = [e.type for e in events]
        assert "Warning" in types

    @pytest.mark.anyio
    async def test_reads_work_on_all_watched_namespaces(
        self, client_dry: KubernetesClient
    ) -> None:
        for ns in WATCHED:
            pods = await client_dry.list_pods(ns)
            assert isinstance(pods, list)


# ── Namespace guard — reads ───────────────────────────────────────────────────


class TestNamespaceGuardReads:
    @pytest.mark.anyio
    async def test_list_pods_unwatched_raises(self, client_dry: KubernetesClient) -> None:
        with pytest.raises(NamespaceNotWatchedError) as exc_info:
            await client_dry.list_pods("kube-system")
        assert "kube-system" in str(exc_info.value)

    @pytest.mark.anyio
    async def test_get_pod_logs_unwatched_raises(self, client_dry: KubernetesClient) -> None:
        with pytest.raises(NamespaceNotWatchedError):
            await client_dry.get_pod_logs("some-pod", "prod")

    @pytest.mark.anyio
    async def test_get_events_unwatched_raises(self, client_dry: KubernetesClient) -> None:
        with pytest.raises(NamespaceNotWatchedError):
            await client_dry.get_events("monitoring")


# ── Namespace guard — writes ──────────────────────────────────────────────────


class TestNamespaceGuardWrites:
    @pytest.mark.anyio
    async def test_restart_deployment_unwatched_raises(
        self, client_live: KubernetesClient
    ) -> None:
        with pytest.raises(NamespaceNotWatchedError):
            await client_live.restart_deployment("my-app", "prod")

    @pytest.mark.anyio
    async def test_rollback_deployment_unwatched_raises(
        self, client_live: KubernetesClient
    ) -> None:
        with pytest.raises(NamespaceNotWatchedError):
            await client_live.rollback_deployment("my-app", "prod")

    @pytest.mark.anyio
    async def test_scale_deployment_unwatched_raises(
        self, client_live: KubernetesClient
    ) -> None:
        with pytest.raises(NamespaceNotWatchedError):
            await client_live.scale_deployment("my-app", "prod", replicas=3)

    @pytest.mark.anyio
    async def test_set_memory_limit_unwatched_raises(
        self, client_live: KubernetesClient
    ) -> None:
        with pytest.raises(NamespaceNotWatchedError):
            await client_live.set_memory_limit("my-app", "prod", "app", "256Mi")

    @pytest.mark.anyio
    async def test_namespace_guard_checked_before_dry_run(
        self, client_dry: KubernetesClient
    ) -> None:
        """NamespaceNotWatchedError must be raised even when DRY_RUN=true,
        confirming the guard runs before the DryRunError backstop."""
        with pytest.raises(NamespaceNotWatchedError):
            await client_dry.restart_deployment("my-app", "prod")


# ── DryRunError backstop — writes ─────────────────────────────────────────────


class TestDryRunBackstop:
    @pytest.mark.anyio
    async def test_restart_dry_run_raises(self, client_dry: KubernetesClient) -> None:
        with pytest.raises(DryRunError) as exc_info:
            await client_dry.restart_deployment("ghost-app", "default")
        assert "restart_deployment" in str(exc_info.value)

    @pytest.mark.anyio
    async def test_rollback_dry_run_raises(self, client_dry: KubernetesClient) -> None:
        with pytest.raises(DryRunError):
            await client_dry.rollback_deployment("ghost-app", "default")

    @pytest.mark.anyio
    async def test_scale_dry_run_raises(self, client_dry: KubernetesClient) -> None:
        with pytest.raises(DryRunError):
            await client_dry.scale_deployment("ghost-app", "default", replicas=2)

    @pytest.mark.anyio
    async def test_set_memory_limit_dry_run_raises(
        self, client_dry: KubernetesClient
    ) -> None:
        with pytest.raises(DryRunError):
            await client_dry.set_memory_limit(
                "ghost-app", "default", "app", "512Mi"
            )

    @pytest.mark.anyio
    async def test_writes_succeed_when_live(self, client_live: KubernetesClient) -> None:
        """With DRY_RUN=false writes return a dict, not an exception."""
        result = await client_live.restart_deployment("ghost-app", "default")
        assert isinstance(result, dict)
        assert result.get("status") is not None


# ── Hypothesis: namespace guard applies to any unwatched namespace ─────────────


# Strategy: any string that is NOT in WATCHED.
_unwatched_namespaces = st.text(
    alphabet=st.characters(whitelist_categories=("Ll", "Lu", "Nd"), whitelist_characters="-"),
    min_size=1,
).filter(lambda ns: ns not in WATCHED and ns.strip() != "")


@h_settings(max_examples=50)
@given(namespace=_unwatched_namespaces)
def test_any_unwatched_namespace_refused_reads(namespace: str) -> None:
    """For any namespace not in WATCHED_NAMESPACES every read raises NamespaceNotWatchedError."""
    import asyncio

    client = KubernetesClient(Settings(dry_run=True, watched_namespaces=WATCHED))

    async def _run() -> None:
        with pytest.raises(NamespaceNotWatchedError):
            await client.list_pods(namespace)
        with pytest.raises(NamespaceNotWatchedError):
            await client.get_pod_logs("any-pod", namespace)
        with pytest.raises(NamespaceNotWatchedError):
            await client.get_events(namespace)

    asyncio.run(_run())


@h_settings(max_examples=50)
@given(namespace=_unwatched_namespaces)
def test_any_unwatched_namespace_refused_writes(namespace: str) -> None:
    """For any namespace not in WATCHED_NAMESPACES every write raises NamespaceNotWatchedError."""
    import asyncio

    # DRY_RUN=false so we confirm the namespace guard fires before the write attempt.
    client = KubernetesClient(Settings(dry_run=False, watched_namespaces=WATCHED))

    async def _run() -> None:
        with pytest.raises(NamespaceNotWatchedError):
            await client.restart_deployment("app", namespace)
        with pytest.raises(NamespaceNotWatchedError):
            await client.rollback_deployment("app", namespace)
        with pytest.raises(NamespaceNotWatchedError):
            await client.scale_deployment("app", namespace, replicas=1)
        with pytest.raises(NamespaceNotWatchedError):
            await client.set_memory_limit("app", namespace, "app", "256Mi")

    asyncio.run(_run())
