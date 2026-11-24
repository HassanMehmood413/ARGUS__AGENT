"""Summon chaos: break a demo app on purpose, so the demo has something to fix.

A demo tool, never an agent action (steering ``tech.md``, "Demo chaos tools"):

- It is not in the ACTIONS registry, the LLM cannot propose it, and the agent
  cannot reach it: nothing under ``app/agents`` or ``app/actions`` imports this
  module, and its client is not one of the agent's ``Clients``.
- It exists only when DEMO_MODE=true and a real cluster is read, and every
  request needs the access code (``app/api/chaos.py``).
- It patches only Deployments labelled ``argus.dev/victim: "true"`` in a watched
  namespace, and only the three that have a recipe.
- It acts as a service account of its own, ``argus-chaos``, by impersonation;
  that account may only read and patch those three apps
  (``deploy/argus-chaos-rbac.yaml``).  Its field manager, ``argus-chaos``,
  tells its writes apart from Argus's in the Deployment's history.
- It never deletes anything, and it is rate limited: once per app every 90
  seconds, ten times in all every 10 minutes.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.config import Settings

logger = logging.getLogger(__name__)

CHAOS_ACCOUNT = "system:serviceaccount:argus:argus-chaos"
"""Who chaos acts as (impersonation): never Argus's own account."""

CHAOS_FIELD_MANAGER = "argus-chaos"
STRATEGIC_MERGE = "application/strategic-merge-patch+json"
"""Containers and their env merge by name: the patch changes one field."""

VICTIM_LABEL = "argus.dev/victim"
CONTAINER = "app"

PER_APP_SECONDS = 90.0
WINDOW_SECONDS = 600.0
WINDOW_LIMIT = 10

LEAK_LIMIT = "64Mi"
CURSED_IMAGE = "busybox:2.0-cursed"
"""The release that does not exist: the same as cluster/victims/broken/."""


@dataclass(frozen=True)
class Recipe:
    app: str
    name: str
    """The button's words."""

    effect: str
    """What the button does, in one sentence."""

    then: str
    """What Argus is expected to do about it."""

    build: Callable[[datetime], dict[str, Any]]
    """The strategic merge patch, built at the moment of the click."""

    broken: Callable[[Any], bool]
    """Whether the Deployment is already broken this way (nothing to do)."""


def _container_patch(change: dict[str, Any]) -> dict[str, Any]:
    return {"spec": {"template": {"spec": {"containers": [{"name": CONTAINER, **change}]}}}}


def _container(deployment: Any) -> Any:
    containers = deployment.spec.template.spec.containers or []
    return next((c for c in containers if c.name == CONTAINER), None)


def _memory_limit(deployment: Any) -> str | None:
    container = _container(deployment)
    limits = container.resources.limits if container and container.resources else None
    limit = (limits or {}).get("memory")
    return limit if isinstance(limit, str) else None


def _image(deployment: Any) -> str | None:
    container = _container(deployment)
    image = container.image if container else None
    return image if isinstance(image, str) else None


def _freeze(now: datetime) -> dict[str, Any]:
    return _container_patch(
        {"env": [{"name": "FREEZE_REQUESTED_AT", "value": str(int(now.timestamp()))}]}
    )


RECIPES: dict[str, Recipe] = {
    "memory-zombie": Recipe(
        app="memory-zombie",
        name="Memory leak",
        effect=f"Sets its memory limit back to {LEAK_LIMIT}: it is killed for using too much.",
        then="Argus finds the kill and asks you to raise the limit (medium risk).",
        build=lambda now: _container_patch({"resources": {"limits": {"memory": LEAK_LIMIT}}}),
        broken=lambda deployment: _memory_limit(deployment) == LEAK_LIMIT,
    ),
    "cursed-release": Recipe(
        app="cursed-release",
        name="Cursed release",
        effect=f"Releases an image that does not exist: {CURSED_IMAGE}.",
        then="Argus finds the bad image and asks you to roll it back (medium risk).",
        build=lambda now: _container_patch({"image": CURSED_IMAGE}),
        broken=lambda deployment: _image(deployment) == CURSED_IMAGE,
    ),
    "frozen-specter": Recipe(
        app="frozen-specter",
        name="Freeze now",
        effect="Freezes it: it keeps running but stops answering 20 seconds later.",
        then="Argus restarts it by itself (low risk) and checks that it answers again.",
        build=_freeze,
        broken=lambda deployment: False,
    ),
}

NO_BUTTON = {
    "crash-wraith": (
        "crash-wraith is broken from the start on purpose: it shows what Argus does "
        "when no fix can help."
    ),
}


class ChaosRefused(Exception):
    """A chaos request that is not carried out, with the HTTP answer to give."""

    def __init__(self, status: int, message: str, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.retry_after = retry_after


@dataclass(frozen=True)
class ChaosDone:
    app: str
    namespace: str
    recipe: str
    effect: str
    then: str


@dataclass
class ChaosLimits:
    """Once per app every 90 s, ten in all every 10 min."""

    clock: Callable[[], float] = time.monotonic
    _last: dict[str, float] = field(default_factory=dict)
    _recent: deque[float] = field(default_factory=deque)

    def wait_for(self, app: str) -> float:
        """Seconds until *app* may be broken again; 0 when it may be now."""
        now = self.clock()
        while self._recent and now - self._recent[0] >= WINDOW_SECONDS:
            self._recent.popleft()
        per_app = PER_APP_SECONDS - (now - self._last[app]) if app in self._last else 0.0
        overall = (
            WINDOW_SECONDS - (now - self._recent[0]) if len(self._recent) >= WINDOW_LIMIT else 0.0
        )
        return max(0.0, per_app, overall)

    def record(self, app: str) -> None:
        now = self.clock()
        self._last[app] = now
        self._recent.append(now)


def _refusal(status: int | None) -> ChaosRefused:
    """What a refused cluster call means for the person who pressed the button."""
    if status == 404:
        return ChaosRefused(404, "That app does not exist in this namespace.")
    if status == 403:
        return ChaosRefused(
            403,
            "Chaos may not touch this app: apply deploy/argus-chaos-rbac.yaml to give "
            "the argus-chaos account its permissions.",
        )
    return ChaosRefused(502, f"The cluster refused the change (HTTP {status}).")


class ChaosClient:
    """Reads and patches the three demo apps, as argus-chaos.

    Its own class: the agent's Kubernetes client cannot do this, and this one
    can do nothing else.  There is no delete here, and no way to name another
    Deployment than one with a recipe.
    """

    def __init__(
        self,
        settings: Settings,
        apps_api: Any | None = None,
        limits: ChaosLimits | None = None,
    ) -> None:
        """*apps_api* replaces the official API object in tests."""
        self._settings = settings
        self._timeout = float(settings.kubernetes_timeout_seconds)
        if apps_api is None:
            # Loaded here so that a process without chaos never imports them.
            from kubernetes import client as k8s

            from app.integrations.kubernetes_real import load_api_client

            api_client = load_api_client(settings)
            api_client.set_default_header("Impersonate-User", CHAOS_ACCOUNT)
            apps_api = k8s.AppsV1Api(api_client)
        self._apps = apps_api
        self.limits = limits or ChaosLimits()
        self._lock = asyncio.Lock()

    async def _call(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        import urllib3
        from kubernetes.client.exceptions import ApiException

        def run() -> Any:
            return fn(*args, _request_timeout=self._timeout, **kwargs)

        try:
            return await asyncio.wait_for(asyncio.to_thread(run), timeout=self._timeout + 2)
        except TimeoutError as exc:
            raise ChaosRefused(504, "The cluster did not answer in time.") from exc
        except ApiException as exc:
            raise _refusal(exc.status) from exc
        except urllib3.exceptions.HTTPError as exc:
            raise ChaosRefused(502, "The cluster could not be reached.") from exc

    async def summon(self, app: str, namespace: str, now: datetime) -> ChaosDone:
        """Break *app* by its recipe, if every guard allows it."""
        if namespace not in self._settings.watched_namespaces:
            raise ChaosRefused(403, f"Namespace '{namespace}' is not watched by Argus.")
        recipe = RECIPES.get(app)
        if recipe is None:
            raise ChaosRefused(400, NO_BUTTON.get(app, f"'{app}' has no chaos button."))
        async with self._lock:
            wait = self.limits.wait_for(app)
            if wait > 0:
                seconds = int(wait) + 1
                raise ChaosRefused(
                    429, f"Wait {seconds} s before you break it again.", retry_after=seconds
                )
            deployment = await self._call(self._apps.read_namespaced_deployment, app, namespace)
            labels = (deployment.metadata.labels if deployment.metadata else None) or {}
            if labels.get(VICTIM_LABEL) != "true":
                raise ChaosRefused(403, f"{app} is not a demo app: chaos leaves it alone.")
            if recipe.broken(deployment):
                raise ChaosRefused(409, f"{app} is already broken this way.")
            await self._call(
                self._apps.patch_namespaced_deployment,
                app,
                namespace,
                recipe.build(now),
                field_manager=CHAOS_FIELD_MANAGER,
                field_validation="Strict",
                _content_type=STRATEGIC_MERGE,
            )
            self.limits.record(app)
        logger.info("Chaos: %s in %s (%s)", app, namespace, recipe.name)
        return ChaosDone(
            app=app,
            namespace=namespace,
            recipe=recipe.name,
            effect=recipe.effect,
            then=recipe.then,
        )


def build_chaos(settings: Settings) -> ChaosClient | None:
    """The chaos client, only for the demo on a real cluster; None otherwise."""
    if not settings.demo_mode or settings.kubernetes_mode != "real":
        return None
    return ChaosClient(settings)
