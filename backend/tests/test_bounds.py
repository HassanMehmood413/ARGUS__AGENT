"""Tests for app.actions.bounds: the bounds against the live Deployment (P4-T01).

Covers:
- Every row of the bounds table (design, "Bounds against the live state"):
  set_memory_limit, scale_deployment, rollback_deployment, restart_deployment,
  each refused with a reason a human can read, and the edges that are allowed.
- A rollback without a revision resolves to the previous one.
- as_int, the integer reader shared with the guardrails.

Property 2 (Hypothesis): for any live Deployment and any action that reaches
execute_action, a write is sent exactly when the change is inside the bounds
against that live Deployment, and the patch changes only the fields of its
action.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from hypothesis import event, given
from hypothesis import settings as h_settings
from hypothesis import strategies as st

from app.actions.bounds import ActionRefusedError, as_int, check_bounds
from app.actions.registry import ACTIONS, execute_action
from app.config import Settings
from app.integrations.kubernetes import ContainerSnapshot, DeploymentSnapshot
from app.integrations.kubernetes_real import RealKubernetesClient
from tests import kube_fixtures as kf

MI = 1024**2


def _snapshot(
    *,
    replicas: int = 2,
    revision: int = 3,
    memory_limit: str | None = "64Mi",
    containers: list[ContainerSnapshot] | None = None,
) -> DeploymentSnapshot:
    return DeploymentSnapshot(
        name="web",
        namespace="crypt",
        revision=revision,
        generation=1,
        observed_generation=1,
        replicas=replicas,
        ready_replicas=0,
        updated_replicas=replicas,
        available_replicas=0,
        containers=containers
        if containers is not None
        else [ContainerSnapshot(name="app", image="web:1", memory_limit=memory_limit)],
    )


def _check(
    action: str,
    params: dict[str, Any],
    before: DeploymentSnapshot | None = None,
    revisions: tuple[int, ...] = (1, 2, 3),
    settings: Settings | None = None,
) -> dict[str, Any]:
    return check_bounds(action, params, before or _snapshot(), revisions, settings or Settings())


def _refused(action: str, params: dict[str, Any], **kwargs: Any) -> str:
    with pytest.raises(ActionRefusedError) as raised:
        _check(action, params, **kwargs)
    return raised.value.reason


# ── set_memory_limit ──────────────────────────────────────────────────────────


class TestMemoryLimit:
    def test_an_increase_up_to_double_is_allowed(self) -> None:
        params = {"container": "app", "memory_limit": "128Mi"}
        assert _check("set_memory_limit", params) == params
        assert _check("set_memory_limit", {"container": "app", "memory_limit": "96Mi"})

    def test_a_container_that_is_gone(self) -> None:
        reason = _refused("set_memory_limit", {"container": "sidecar", "memory_limit": "128Mi"})
        assert reason == "Container sidecar is no longer a container of web."

    @pytest.mark.parametrize("current", [None, "lots", "0"])
    def test_an_unknown_current_limit(self, current: str | None) -> None:
        reason = _refused(
            "set_memory_limit",
            {"container": "app", "memory_limit": "128Mi"},
            before=_snapshot(memory_limit=current),
        )
        assert "no readable memory limit now" in reason

    @pytest.mark.parametrize("wanted", ["64Mi", "32Mi", "64M"])
    def test_not_an_increase(self, wanted: str) -> None:
        reason = _refused("set_memory_limit", {"container": "app", "memory_limit": wanted})
        assert reason == (
            f"The memory limit of container app of web is already 64Mi; {wanted} would not "
            "raise it."
        )

    def test_more_than_double(self) -> None:
        reason = _refused("set_memory_limit", {"container": "app", "memory_limit": "129Mi"})
        assert "more than twice" in reason and "(64Mi)" in reason

    def test_above_max_memory_limit(self) -> None:
        before = _snapshot(memory_limit="768Mi")
        reason = _refused(
            "set_memory_limit", {"container": "app", "memory_limit": "1100Mi"}, before=before
        )
        assert reason == "1100Mi is above MAX_MEMORY_LIMIT=1Gi."
        assert _check("set_memory_limit", {"container": "app", "memory_limit": "1Gi"}, before)

    def test_the_container_is_found_among_several(self) -> None:
        before = _snapshot(
            containers=[
                ContainerSnapshot(name="sidecar", image="envoy:1", memory_limit="1Gi"),
                ContainerSnapshot(name="app", image="web:1", memory_limit="64Mi"),
            ]
        )
        params = {"container": "app", "memory_limit": "128Mi"}
        assert _check("set_memory_limit", params, before) == params


# ── scale_deployment ──────────────────────────────────────────────────────────


class TestScale:
    def test_up_to_double_is_allowed(self) -> None:
        assert _check("scale_deployment", {"replicas": 3}) == {"replicas": 3}
        assert _check("scale_deployment", {"replicas": 4}) == {"replicas": 4}

    def test_scaled_to_zero(self) -> None:
        reason = _refused("scale_deployment", {"replicas": 1}, before=_snapshot(replicas=0))
        assert reason == "web is scaled to zero; Argus does not start a stopped Deployment."

    @pytest.mark.parametrize("wanted", [2, 1, 0])
    def test_not_more_than_now(self, wanted: int) -> None:
        reason = _refused("scale_deployment", {"replicas": wanted})
        assert reason == (
            f"web runs 2 replica(s) now; Argus only scales up, and {wanted} is not more."
        )

    def test_more_than_double(self) -> None:
        assert "more than twice the 2" in _refused("scale_deployment", {"replicas": 5})

    def test_above_max_replicas(self) -> None:
        reason = _refused("scale_deployment", {"replicas": 6}, before=_snapshot(replicas=4))
        assert reason == "6 replicas is outside MIN_REPLICAS=1 to MAX_REPLICAS=5."

    def test_below_min_replicas(self) -> None:
        reason = _refused(
            "scale_deployment",
            {"replicas": 2},
            before=_snapshot(replicas=1),
            settings=Settings(min_replicas=3, max_replicas=5),
        )
        assert reason == "2 replicas is outside MIN_REPLICAS=3 to MAX_REPLICAS=5."


# ── rollback_deployment ───────────────────────────────────────────────────────


class TestRollback:
    def test_without_a_revision_the_previous_one(self) -> None:
        assert _check("rollback_deployment", {"revision": 0}) == {"revision": 2}
        assert _check("rollback_deployment", {}, revisions=(3, 1)) == {"revision": 1}

    def test_a_named_earlier_revision(self) -> None:
        assert _check("rollback_deployment", {"revision": 1}) == {"revision": 1}

    def test_no_earlier_revision(self) -> None:
        reason = _refused("rollback_deployment", {"revision": 0}, revisions=(3,))
        assert reason == "web has no earlier revision to return to (it is at revision 3)."

    def test_an_unknown_current_revision_has_nothing_earlier(self) -> None:
        reason = _refused("rollback_deployment", {"revision": 0}, before=_snapshot(revision=0))
        assert "no earlier revision" in reason

    @pytest.mark.parametrize("wanted", [3, 4, 9])
    def test_a_named_revision_that_is_not_earlier(self, wanted: int) -> None:
        reason = _refused("rollback_deployment", {"revision": wanted}, revisions=(1, 2, 3, 4))
        assert reason == (
            f"Revision {wanted} is not an earlier revision of web (it is at revision 3; "
            "earlier revisions: 2, 1)."
        )


# ── restart_deployment and the rest ───────────────────────────────────────────


class TestOther:
    def test_a_restart_is_never_refused_here(self) -> None:
        assert _check("restart_deployment", {}, before=_snapshot(replicas=0)) == {}

    def test_an_action_without_bounds_is_a_programming_error(self) -> None:
        with pytest.raises(ValueError, match="delete_deployment"):
            _check("delete_deployment", {})

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (3, 3), (3.0, 3), (" 4 ", 4), ("04", 4), ("\u0664", 4),
            (True, None), (2.5, None), ("x", None), ("\u00b2", None),
        ],
    )
    def test_as_int(self, value: Any, expected: int | None) -> None:
        assert as_int(value) == expected


# ── Property 2: a write stays inside its bounds ───────────────────────────────


def _changed(before: Any, after: Any, path: str = "") -> set[str]:
    """Dotted paths of the leaves that differ between two JSON values.

    A map that is missing on one side counts as empty, so a new key inside it
    is reported as that key, not as the whole map."""
    if isinstance(before, dict) and after is None:
        after = {}
    if isinstance(after, dict) and before is None:
        before = {}
    if isinstance(before, dict) and isinstance(after, dict):
        changed: set[str] = set()
        for key in before.keys() | after.keys():
            changed |= _changed(before.get(key), after.get(key), f"{path}.{key}" if path else key)
        return changed
    if isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        changed = set()
        for index, (old, new) in enumerate(zip(before, after, strict=True)):
            changed |= _changed(old, new, f"{path}[{index}]")
        return changed
    return set() if before == after else {path}


_ALLOWED = {
    "restart_deployment": lambda p: (
        p == "spec.template.metadata.annotations.kubectl.kubernetes.io/restartedAt"
    ),
    "scale_deployment": lambda p: p == "spec.replicas",
    "set_memory_limit": lambda p: p == "spec.template.spec.containers[0].resources.limits.memory",
    "rollback_deployment": lambda p: p.startswith("spec.template."),
}
"""For each action, the only fields of the Deployment its patch may change
(besides ``metadata.generation``, which the API server raises)."""


def _in_bounds(
    action: str,
    *,
    replicas: int,
    limit_mi: int | None,
    revision: int,
    wanted_replicas: int,
    wanted_mi: int,
    wanted_revision: int,
    settings: Settings,
) -> bool:
    """The bounds, stated independently of app.actions.bounds."""
    if action == "restart_deployment":
        return True
    if action == "scale_deployment":
        return (
            0 < replicas < wanted_replicas <= 2 * replicas
            and settings.min_replicas <= wanted_replicas <= settings.max_replicas
        )
    if action == "set_memory_limit":
        return limit_mi is not None and limit_mi < wanted_mi <= min(2 * limit_mi, 1024)
    target = wanted_revision or revision - 1
    return 1 <= target < revision


@st.composite
def _cases(draw: st.DrawFn) -> dict[str, Any]:
    """A live Deployment and the parameters of an action on it.  The wanted
    values are drawn around the live ones, so every action is often inside
    its bounds, just outside them, and far outside them."""
    replicas = draw(st.integers(0, 6))
    limit_mi = draw(st.none() | st.sampled_from([16, 64, 100, 512, 700, 1024]))
    base = limit_mi or 64
    edges = [base // 2, base, base + 1, base * 3 // 2, base * 2, base * 2 + 1, 1024, 1025]
    return {
        "replicas": replicas,
        "limit_mi": limit_mi,
        "revision": draw(st.integers(1, 4)),
        "wanted_replicas": max(0, replicas + draw(st.integers(-2, 7))),
        "wanted_mi": draw(st.sampled_from(edges) | st.integers(1, 2500)),
        "wanted_revision": draw(st.integers(0, 5)),
    }


@pytest.mark.parametrize("action", sorted(ACTIONS))
@h_settings(max_examples=150, deadline=None)
@given(case=_cases())
def test_property_2_a_write_stays_inside_its_bounds(action: str, case: dict[str, Any]) -> None:
    replicas, limit_mi, revision = (
        case["replicas"],
        case["limit_mi"],
        case["revision"],
    )
    wanted_replicas, wanted_mi, wanted_revision = (
        case["wanted_replicas"],
        case["wanted_mi"],
        case["wanted_revision"],
    )
    settings = Settings(kubernetes_mode="real", dry_run=False, watched_namespaces=["crypt"])
    memory = f"{limit_mi}Mi" if limit_mi is not None else None
    apps = kf.FakeAppsApi(
        deployments=[
            kf.deployment(
                "web",
                revision=revision,
                replicas=replicas,
                containers=[kf.container(memory_limit=memory, memory_request=None)],
            )
        ],
        replica_sets=[
            kf.replica_set(f"web-rev{r}", "web", revision=r, image=f"web:{r}")
            for r in range(1, revision + 1)
        ],
    )
    client = RealKubernetesClient(settings, core_api=kf.FakeCoreApi(), apps_api=apps)
    params = {
        "deployment_name": "web",
        "namespace": "crypt",
        "replicas": wanted_replicas,
        "container": "app",
        "memory_limit": f"{wanted_mi}Mi",
        "revision": wanted_revision,
    }
    before = kf.as_json(apps.deployment_named("web"))

    record = asyncio.run(execute_action(action, params, settings, client=client))

    after = kf.as_json(apps.deployment_named("web"))
    expected = _in_bounds(
        action,
        replicas=replicas,
        limit_mi=limit_mi,
        revision=revision,
        wanted_replicas=wanted_replicas,
        wanted_mi=wanted_mi,
        wanted_revision=wanted_revision,
        settings=settings,
    )
    sent = apps.bodies()
    event(f"{action}: {record.status}")
    assert bool(sent) == expected, record.message
    if not expected:
        assert record.status == "refused"
        assert after == before
        return
    assert len(sent) == 1
    assert record.status == "applied"
    changed = _changed(before, after) - {"metadata.generation"}
    assert changed, "an applied fix changed nothing"
    assert all(_ALLOWED[action](path) for path in changed), changed
