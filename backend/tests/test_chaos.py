"""Tests for the demo's chaos buttons (app.demo.chaos, app.api.chaos).

Covers:
- Each recipe patches one field of the container "app", as its own field
  manager, and says when the app is already broken that way.
- The guards: a watched namespace, a Deployment labelled as a victim, an app
  with a recipe (crash-wraith has none, on purpose), the rate limits.
- The endpoint: only in the demo, only with a real cluster, behind the access
  code; 202 with what was done; 429 with Retry-After.
- Chaos acts as its own account (impersonation), is not one of the agent's
  clients, and nothing the agent runs imports it.
- deploy/argus-chaos-rbac.yaml gives that account exactly the three demo apps.

Hypothesis property tests (Property 2 of spec phase-5-haunted-ui):
- For any app, namespace and victim label, chaos patches only a Deployment with
  a recipe, labelled argus.dev/victim "true", in a watched namespace; it never
  calls anything but read and patch.
- For any sequence of presses, no app is broken twice within 90 seconds and no
  more than ten breaks happen within 10 minutes.
"""

from __future__ import annotations

import ast
import asyncio
import dataclasses
from collections.abc import Callable, Generator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from hypothesis import given
from hypothesis import settings as h_settings
from hypothesis import strategies as st
from pydantic import SecretStr
from sqlalchemy import Engine

import app as app_package
from app.actions.registry import ACTIONS
from app.config import Settings
from app.demo.chaos import (
    CHAOS_ACCOUNT,
    CHAOS_FIELD_MANAGER,
    CURSED_IMAGE,
    LEAK_LIMIT,
    PER_APP_SECONDS,
    RECIPES,
    STRATEGIC_MERGE,
    VICTIM_LABEL,
    WINDOW_LIMIT,
    WINDOW_SECONDS,
    ChaosClient,
    ChaosLimits,
    ChaosRefused,
    build_chaos,
)
from app.integrations.clients import Clients
from app.integrations.kubernetes_fake import FakeKubernetesClient
from app.integrations.prometheus import FakeMetricsClient
from app.main import create_app
from tests import kube_fixtures as kf

WATCHED = ["crypt"]
NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
CODE = "correct-horse-battery-staple"
REPO = Path(__file__).resolve().parents[2]
CHAOS_RBAC = REPO / "deploy" / "argus-chaos-rbac.yaml"


def _healthy_victims() -> list[Any]:
    """The demo apps after Argus fixed them: each can be broken again."""
    return [
        kf.deployment(
            "memory-zombie",
            containers=[
                kf.container(
                    image="python:3.11-alpine", memory_limit="128Mi", memory_request="32Mi"
                )
            ],
        ),
        kf.deployment("cursed-release", revision=3, ready=1),
        kf.deployment("frozen-specter", ready=1),
        kf.deployment("crash-wraith"),
    ]


def _client(
    deployments: list[Any] | None = None, clock: Callable[[], float] | None = None
) -> tuple[ChaosClient, kf.FakeAppsApi]:
    apps = kf.FakeAppsApi(
        deployments=_healthy_victims() if deployments is None else deployments, replica_sets=[]
    )
    limits = ChaosLimits(clock=clock) if clock is not None else ChaosLimits()
    return ChaosClient(Settings(watched_namespaces=WATCHED), apps_api=apps, limits=limits), apps


def _container(deployment: Any) -> Any:
    return next(c for c in deployment.spec.template.spec.containers if c.name == "app")


# ── The recipes ───────────────────────────────────────────────────────────────


class TestRecipes:
    @pytest.mark.anyio
    async def test_a_memory_leak_sets_the_limit_back(self) -> None:
        client, apps = _client()
        done = await client.summon("memory-zombie", "crypt", NOW)

        assert (done.app, done.recipe) == ("memory-zombie", "Memory leak")
        container = _container(apps.deployment_named("memory-zombie"))
        assert container.resources.limits["memory"] == LEAK_LIMIT
        assert container.resources.requests["memory"] == "32Mi"
        (call,) = apps.called("patch_namespaced_deployment")
        assert call["field_manager"] == CHAOS_FIELD_MANAGER
        assert call["_content_type"] == STRATEGIC_MERGE
        assert call["field_validation"] == "Strict"

    @pytest.mark.anyio
    async def test_a_cursed_release_ships_an_image_that_does_not_exist(self) -> None:
        client, apps = _client()
        await client.summon("cursed-release", "crypt", NOW)
        assert _container(apps.deployment_named("cursed-release")).image == CURSED_IMAGE

    @pytest.mark.anyio
    async def test_a_freeze_asks_for_it_now(self) -> None:
        client, apps = _client()
        await client.summon("frozen-specter", "crypt", NOW)
        env = {
            item.name: item.value
            for item in _container(apps.deployment_named("frozen-specter")).env
        }
        assert env == {"FREEZE_REQUESTED_AT": str(int(NOW.timestamp()))}

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        ("app", "container"),
        [
            ("memory-zombie", kf.container(memory_limit=LEAK_LIMIT)),
            ("cursed-release", kf.container(image=CURSED_IMAGE)),
        ],
    )
    async def test_an_app_already_broken_this_way_is_left_alone(
        self, app: str, container: Any
    ) -> None:
        client, apps = _client([kf.deployment(app, containers=[container])])
        with pytest.raises(ChaosRefused) as refused:
            await client.summon(app, "crypt", NOW)
        assert (refused.value.status, refused.value.message) == (
            409,
            f"{app} is already broken this way.",
        )
        assert apps.called("patch_namespaced_deployment") == []


# ── The guards ────────────────────────────────────────────────────────────────


class TestGuards:
    @pytest.mark.anyio
    async def test_an_unwatched_namespace_is_refused_without_a_call(self) -> None:
        client, apps = _client()
        with pytest.raises(ChaosRefused) as refused:
            await client.summon("memory-zombie", "kube-system", NOW)
        assert refused.value.status == 403
        assert apps.calls == []

    @pytest.mark.anyio
    async def test_crash_wraith_has_no_button_on_purpose(self) -> None:
        client, apps = _client()
        with pytest.raises(ChaosRefused) as refused:
            await client.summon("crash-wraith", "crypt", NOW)
        assert refused.value.status == 400
        assert "broken from the start on purpose" in refused.value.message
        assert apps.calls == []

    @pytest.mark.anyio
    async def test_an_app_without_a_recipe_is_refused(self) -> None:
        client, apps = _client()
        with pytest.raises(ChaosRefused) as refused:
            await client.summon("payments-api", "crypt", NOW)
        assert (refused.value.status, refused.value.message) == (
            400,
            "'payments-api' has no chaos button.",
        )
        assert apps.calls == []

    @pytest.mark.anyio
    async def test_an_app_not_labelled_as_a_victim_is_left_alone(self) -> None:
        someone_elses = kf.deployment(
            "memory-zombie", containers=[kf.container(memory_limit="128Mi")]
        )
        someone_elses.metadata.labels = {"app": "memory-zombie"}
        client, apps = _client([someone_elses])
        with pytest.raises(ChaosRefused) as refused:
            await client.summon("memory-zombie", "crypt", NOW)
        assert refused.value.status == 403
        assert apps.called("patch_namespaced_deployment") == []

    @pytest.mark.anyio
    async def test_the_same_app_waits_90_seconds(self) -> None:
        now = [0.0]
        client, apps = _client(clock=lambda: now[0])
        await client.summon("frozen-specter", "crypt", NOW)

        now[0] += PER_APP_SECONDS - 10
        with pytest.raises(ChaosRefused) as refused:
            await client.summon("frozen-specter", "crypt", NOW)
        assert (refused.value.status, refused.value.retry_after) == (429, 11)
        assert refused.value.message == "Wait 11 s before you break it again."

        now[0] += 10
        await client.summon("frozen-specter", "crypt", NOW)
        assert len(apps.called("patch_namespaced_deployment")) == 2

    @pytest.mark.anyio
    async def test_a_refusal_of_the_cluster_is_said_in_words(self) -> None:
        client, apps = _client()
        apps.failing_calls["read_namespaced_deployment"] = kf.api_error(
            403, "deployments.apps is forbidden", reason="Forbidden"
        )
        with pytest.raises(ChaosRefused) as refused:
            await client.summon("memory-zombie", "crypt", NOW)
        assert refused.value.status == 403
        assert "deploy/argus-chaos-rbac.yaml" in refused.value.message

    @pytest.mark.anyio
    async def test_a_missing_app_is_a_404(self) -> None:
        client, _ = _client([])
        with pytest.raises(ChaosRefused) as refused:
            await client.summon("memory-zombie", "crypt", NOW)
        assert refused.value.status == 404


# ── Fenced off from the agent ─────────────────────────────────────────────────


class TestFence:
    def test_chaos_acts_as_its_own_account(self, monkeypatch: pytest.MonkeyPatch) -> None:
        headers: dict[str, str] = {}

        class ApiClient:
            def set_default_header(self, name: str, value: str) -> None:
                headers[name] = value

        monkeypatch.setattr(
            "app.integrations.kubernetes_real.load_api_client", lambda settings: ApiClient()
        )
        ChaosClient(Settings(kubernetes_mode="real", watched_namespaces=WATCHED))
        assert headers == {"Impersonate-User": CHAOS_ACCOUNT}

    def test_it_exists_only_in_the_demo_with_a_real_cluster(self) -> None:
        assert build_chaos(Settings(demo_mode=False, kubernetes_mode="real")) is None
        assert build_chaos(Settings(demo_mode=True, kubernetes_mode="fake")) is None

    def test_it_is_not_one_of_the_agents_clients_nor_an_action(self) -> None:
        names = {item.name for item in dataclasses.fields(Clients)}
        assert names == {"kubernetes", "metrics", "llm", "notifier"}
        assert not any("chaos" in action for action in ACTIONS)

    def test_nothing_the_agent_runs_imports_it(self) -> None:
        root = Path(app_package.__file__).parent
        for folder in ("agents", "actions", "integrations", "db"):
            for path in (root / folder).rglob("*.py"):
                tree = ast.parse(path.read_text(encoding="utf-8"))
                for node in ast.walk(tree):
                    if isinstance(node, ast.ImportFrom):
                        assert not (node.module or "").startswith("app.demo"), path
                    elif isinstance(node, ast.Import):
                        assert not any(a.name.startswith("app.demo") for a in node.names), path

    def test_the_client_can_not_delete(self) -> None:
        assert not [name for name in dir(ChaosClient) if "delete" in name.lower()]


@pytest.fixture(scope="module")
def documents() -> list[dict[str, Any]]:
    return [doc for doc in yaml.safe_load_all(CHAOS_RBAC.read_text(encoding="utf-8")) if doc]


class TestRbac:
    def _named(self, documents: list[dict[str, Any]], kind: str, name: str) -> dict[str, Any]:
        (found,) = [d for d in documents if d["kind"] == kind and d["metadata"]["name"] == name]
        return found

    def test_no_cluster_wide_grant(self, documents: list[dict[str, Any]]) -> None:
        kinds = {doc["kind"] for doc in documents}
        assert kinds == {"ServiceAccount", "Role", "RoleBinding"}

    def test_the_account_may_read_and_patch_the_three_demo_apps_only(
        self, documents: list[dict[str, Any]]
    ) -> None:
        role = self._named(documents, "Role", "argus-chaos")
        assert role["metadata"]["namespace"] == "crypt"
        (rule,) = role["rules"]
        assert rule["apiGroups"] == ["apps"]
        assert rule["resources"] == ["deployments"]
        assert sorted(rule["resourceNames"]) == sorted(RECIPES)
        assert sorted(rule["verbs"]) == ["get", "patch"]
        binding = self._named(documents, "RoleBinding", "argus-chaos")
        assert binding["roleRef"]["name"] == "argus-chaos"
        (subject,) = binding["subjects"]
        account = f"system:serviceaccount:{subject['namespace']}:{subject['name']}"
        assert account == CHAOS_ACCOUNT

    def test_argus_may_act_as_that_account_and_no_other(
        self, documents: list[dict[str, Any]]
    ) -> None:
        role = self._named(documents, "Role", "argus-act-as-chaos")
        (rule,) = role["rules"]
        assert rule == {
            "apiGroups": [""],
            "resources": ["serviceaccounts"],
            "resourceNames": ["argus-chaos"],
            "verbs": ["impersonate"],
        }
        binding = self._named(documents, "RoleBinding", "argus-act-as-chaos")
        (subject,) = binding["subjects"]
        assert (subject["name"], subject["namespace"]) == ("argus-agent", "argus")


# ── The endpoint ──────────────────────────────────────────────────────────────


@pytest.fixture()
def demo(
    db_engine: Engine, tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> Generator[Callable[..., tuple[TestClient, kf.FakeAppsApi]], None, None]:
    """The demo on a 'real' cluster, served by the fakes."""
    import app.db.session as db_session_module

    opened: list[TestClient] = []

    def _make(**overrides: Any) -> tuple[TestClient, kf.FakeAppsApi]:
        values: dict[str, Any] = {
            "demo_mode": True,
            "kubernetes_mode": "real",
            "watched_namespaces": WATCHED,
            "access_code": SecretStr(CODE),
            "webhook_token": SecretStr("webhook-token-for-the-tests"),
            "watch_interval_seconds": 0,
        }
        values.update(overrides)
        settings = tmp_settings.model_copy(update=values)
        apps = kf.FakeAppsApi(deployments=_healthy_victims(), replica_sets=[])
        monkeypatch.setattr(
            "app.main.build_clients",
            lambda s: Clients(kubernetes=FakeKubernetesClient(s), metrics=FakeMetricsClient(s)),
        )
        monkeypatch.setattr(
            "app.main.build_chaos",
            lambda s: (
                ChaosClient(s, apps_api=apps)
                if s.demo_mode and s.kubernetes_mode == "real"
                else None
            ),
        )
        test_client = TestClient(create_app(settings))
        test_client.__enter__()
        opened.append(test_client)
        return test_client, apps

    yield _make
    for test_client in opened:
        test_client.__exit__(None, None, None)
    if db_session_module.engine is not db_engine:
        db_session_module.engine.dispose()


def _press(client: TestClient, app: str, code: str | None = CODE) -> Any:
    headers = {"X-Access-Code": code} if code else {}
    return client.post(f"/api/v1/chaos/{app}", headers=headers)


class TestEndpoint:
    def test_the_buttons(self, demo: Callable[..., tuple[TestClient, kf.FakeAppsApi]]) -> None:
        client, _ = demo()
        body = client.get("/api/v1/chaos").json()
        assert body["namespace"] == "crypt"
        assert [(r["app"], r["name"], r["waitSeconds"]) for r in body["recipes"]] == [
            ("memory-zombie", "Memory leak", 0),
            ("cursed-release", "Cursed release", 0),
            ("frozen-specter", "Freeze now", 0),
        ]
        assert all(r["effect"] and r["then"] for r in body["recipes"])

    def test_a_press_breaks_the_app_and_says_what_happens_next(
        self, demo: Callable[..., tuple[TestClient, kf.FakeAppsApi]]
    ) -> None:
        client, apps = demo()
        response = _press(client, "cursed-release")

        assert response.status_code == 202
        assert response.json() == {
            "app": "cursed-release",
            "namespace": "crypt",
            "recipe": "Cursed release",
            "effect": f"Releases an image that does not exist: {CURSED_IMAGE}.",
            "then": "Argus finds the bad image and asks you to roll it back (medium risk).",
        }
        assert _container(apps.deployment_named("cursed-release")).image == CURSED_IMAGE
        listed = client.get("/api/v1/chaos").json()["recipes"]
        assert next(r for r in listed if r["app"] == "cursed-release")["waitSeconds"] > 0

    def test_a_second_press_too_soon_is_429_with_retry_after(
        self, demo: Callable[..., tuple[TestClient, kf.FakeAppsApi]]
    ) -> None:
        client, _ = demo()
        assert _press(client, "frozen-specter").status_code == 202
        again = _press(client, "frozen-specter")
        assert again.status_code == 429
        assert 0 < int(again.headers["Retry-After"]) <= PER_APP_SECONDS + 1

    def test_the_access_code_is_needed(
        self, demo: Callable[..., tuple[TestClient, kf.FakeAppsApi]]
    ) -> None:
        client, apps = demo()
        assert _press(client, "memory-zombie", code=None).status_code == 401
        assert _press(client, "memory-zombie", code="wrong-code-wrong").status_code == 401
        assert apps.calls == []

    def test_crash_wraith_has_no_button(
        self, demo: Callable[..., tuple[TestClient, kf.FakeAppsApi]]
    ) -> None:
        client, _ = demo()
        response = _press(client, "crash-wraith")
        assert response.status_code == 400
        assert "on purpose" in response.json()["detail"]

    def test_outside_the_demo_there_is_no_chaos(
        self, demo: Callable[..., tuple[TestClient, kf.FakeAppsApi]]
    ) -> None:
        client, _ = demo(demo_mode=False, access_code=SecretStr(""), webhook_token=SecretStr(""))
        assert client.get("/api/v1/chaos").status_code == 404
        assert _press(client, "memory-zombie", code=None).status_code == 404

    def test_the_demo_apps_of_fake_mode_cannot_be_broken(
        self, demo: Callable[..., tuple[TestClient, kf.FakeAppsApi]]
    ) -> None:
        client, _ = demo(kubernetes_mode="fake")
        assert client.get("/api/v1/chaos").status_code == 409
        assert _press(client, "memory-zombie").status_code == 409


# ── Property 2 ────────────────────────────────────────────────────────────────

_apps = st.one_of(
    st.sampled_from([*RECIPES, "crash-wraith", "healthy-ghost", "payments-api"]),
    st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789-", min_size=1, max_size=24),
)
_victim_labels = st.sampled_from([None, "true", "false", "True", "1", "", "yes"])


@h_settings(max_examples=150, deadline=None)
@given(
    app=_apps, namespace=st.sampled_from(["crypt", "default", "kube-system"]), victim=_victim_labels
)
def test_property_2_chaos_touches_only_victims_in_watched_namespaces(
    app: str, namespace: str, victim: str | None
) -> None:
    deployment = kf.deployment(
        app, namespace=namespace, containers=[kf.container(memory_limit="128Mi")]
    )
    deployment.metadata.labels = {
        "app": app,
        **({VICTIM_LABEL: victim} if victim is not None else {}),
    }
    client, apps = _client([deployment])

    try:
        asyncio.run(client.summon(app, namespace, NOW))
        patched = True
    except ChaosRefused:
        patched = False

    allowed = namespace in WATCHED and victim == "true" and app in RECIPES
    assert patched is allowed
    assert len(apps.called("patch_namespaced_deployment")) == (1 if allowed else 0)
    assert {name for name, _, _ in apps.calls} <= {
        "read_namespaced_deployment",
        "patch_namespaced_deployment",
    }


@h_settings(max_examples=150, deadline=None)
@given(
    presses=st.lists(
        st.tuples(st.sampled_from(list(RECIPES)), st.floats(min_value=0, max_value=120)),
        max_size=60,
    )
)
def test_property_2_never_more_often_than_the_limits(presses: list[tuple[str, float]]) -> None:
    now = [0.0]
    limits = ChaosLimits(clock=lambda: now[0])
    breaks: list[tuple[str, float]] = []
    for app, gap in presses:
        now[0] += gap
        if limits.wait_for(app) == 0:
            limits.record(app)
            breaks.append((app, now[0]))

    for app in RECIPES:
        times = [at for name, at in breaks if name == app]
        assert all(
            later - earlier >= PER_APP_SECONDS
            for earlier, later in zip(times, times[1:], strict=False)
        )
    times = [at for _, at in breaks]
    for index, start in enumerate(times):
        within = [at for at in times[index:] if at - start < WINDOW_SECONDS]
        assert len(within) <= WINDOW_LIMIT
