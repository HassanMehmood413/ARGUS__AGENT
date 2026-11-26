"""The Summoning Circle: is Argus connected to everything it needs?

Endpoint:
    GET /api/v1/health/components: Kubernetes (each watched namespace on its
    own), Prometheus, how diagnoses are made, the notification channels, and
    the Alertmanager configuration to copy.

The checks are cheap (spec phase-5-haunted-ui R3.4).  The model is never
called: a call costs money, so its line says how diagnoses are made and where
the last one came from.  The cluster is read through the graveyard's 3-second
cache, and the whole answer is kept for 10 seconds, so many open pages load
nothing.  No secret is ever in the answer: no key, no token, no URL that could
carry credentials.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import urlsplit, urlunsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlmodel import Session, col, select

from app.alerting import ALERT_PREFIX, alert_rules, namespaces_pattern
from app.api.apps import ClusterReads, ClusterReadsDep, problem_message
from app.api.deps import ClientsDep, SessionDep, SettingsDep
from app.api.schemas import (
    ComponentsResponse,
    KubernetesCheck,
    LlmCheck,
    NamespaceCheck,
    NotificationsCheck,
    PrometheusCheck,
)
from app.config import Settings
from app.db.models import Incident
from app.integrations.clients import Clients
from app.integrations.kubernetes import KubernetesError
from app.integrations.llm_budget import tokens_used_today
from app.integrations.telegram import approvals_possible

router = APIRouter(prefix="/api/v1", tags=["health"])

CACHE_SECONDS = 10.0
WEBHOOK_PATH = "/api/v1/webhooks/alertmanager"
TOKEN_PLACEHOLDER = "<WEBHOOK_TOKEN>"


def without_credentials(url: str) -> str:
    """*url* with no user, password, query or fragment: safe to show."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.port is not None:
        host = f"{host}:{parts.port}"
    return urlunsplit((parts.scheme, host, parts.path.rstrip("/"), "", ""))


def alertmanager_snippet(settings: Settings) -> str:
    """The Alertmanager configuration that sends the alerts of the watched
    namespaces to Argus, as a copy of what they already do (``continue``).

    Where the webhook token is needed it says ``<WEBHOOK_TOKEN>``: the value
    never leaves the server (Property 3).
    """
    namespaces = namespaces_pattern(settings)
    # Where Alertmanager reaches Argus: in a cluster the Service, not the public address.
    base = (
        settings.alertmanager_base_url
        or settings.public_base_url
        or "http://argus.argus.svc.cluster.local:8000"
    )
    url = f"{without_credentials(base)}{WEBHOOK_PATH}"
    lines = [
        "route:",
        "  routes:",
        "    # Argus gets a copy of its own alerts (the rules above) for the namespaces",
        "    # it watches. Put this first: a route above it without `continue` would",
        "    # keep the alerts from reaching it. The stack's other alerts about the same",
        "    # pods are left out: each would open a second incident for one problem.",
        "    - receiver: argus",
        "      continue: true",
        "      matchers:",
        f'        - namespace =~ "{namespaces}"',
        f'        - alertname =~ "{ALERT_PREFIX}.+"',
        '      group_by: ["namespace", "pod"]',
        "      group_wait: 10s",
        "      group_interval: 1m",
        "      repeat_interval: 1h",
        "receivers:",
        "  - name: argus",
        "    webhook_configs:",
        f"      - url: {url}",
        "        # Argus closes an incident itself; it does not act on resolved alerts.",
        "        send_resolved: false",
    ]
    if settings.webhook_token.get_secret_value():
        lines += [
            "        http_config:",
            "          authorization:",
            "            type: Bearer",
            f"            credentials: {TOKEN_PLACEHOLDER}",
        ]
    lines += [
        "inhibit_rules:",
        "  # One broken container, one incident: an OOM-killed container is also",
        "  # crash-looping and was close to its limit, so only the kill is sent.",
        "  - source_matchers:",
        '      - alertname = "ArgusContainerOOMKilled"',
        "    target_matchers:",
        '      - alertname =~ "ArgusContainerCrashLooping|ArgusContainerMemoryNearLimit"',
        '    equal: ["namespace", "pod", "container"]',
        "  # \"Running but not responding\" is the least specific: a specific alert for",
        "  # the same container holds it back.",
        "  - source_matchers:",
        "      - alertname =~ "
        '"ArgusContainerOOMKilled|ArgusContainerCrashLooping|ArgusContainerImagePullFailed"',
        "    target_matchers:",
        '      - alertname = "ArgusContainerNotResponding"',
        '    equal: ["namespace", "pod", "container"]',
    ]
    return "\n".join(lines) + "\n"


def last_diagnosis_source(session: Session) -> str | None:
    """Who made the newest diagnosis: ``llm``, ``rules`` or ``fallback``."""
    stored = session.exec(
        select(Incident.diagnosis)
        .where(col(Incident.diagnosis).is_not(None))
        .order_by(col(Incident.updated_at).desc())
        .limit(1)
    ).first()
    if stored is None:
        return None
    try:
        data = json.loads(stored)
    except ValueError:
        return None
    source = data.get("source") if isinstance(data, dict) else None
    return source if isinstance(source, str) else None


def llm_check(
    settings: Settings, last_source: str | None, tokens_today: int = 0
) -> LlmCheck:
    """How diagnoses are made, from the settings, the last diagnosis and the
    tokens used today."""
    if settings.llm_provider != "openai":
        return LlmCheck(
            ok=True,
            provider=settings.llm_provider,
            model=None,
            message="Diagnosis by the built-in rules: no model is called.",
        )
    budget = settings.llm_daily_token_budget
    if budget > 0 and tokens_today >= budget:
        return LlmCheck(
            ok=False,
            provider="openai",
            model=settings.openai_model,
            message=(
                f"Today's budget is used up ({tokens_today:,} of {budget:,} tokens): "
                "the built-in rules diagnose until midnight UTC."
            ),
        )
    usage = f" {tokens_today:,} of {budget:,} tokens used today." if budget > 0 else ""
    if last_source == "fallback":
        ok, message = (
            False,
            "The last diagnosis fell back to the built-in rules: the model did not answer.",
        )
    elif last_source == "llm":
        ok, message = True, "The last diagnosis came from the model."
    elif last_source == "rules":
        ok, message = True, "The last diagnosis came from the built-in rules."
    else:
        ok, message = True, "No diagnosis yet: the model is asked about the next incident."
    return LlmCheck(
        ok=ok, provider="openai", model=settings.openai_model, message=message + usage
    )


def notifications_check(settings: Settings, clients: Clients) -> NotificationsCheck:
    channels = clients.notifier.channels if clients.notifier is not None else []
    telegram = "telegram" in channels
    return NotificationsCheck(
        slack="slack" in channels,
        webhook="webhook" in channels,
        telegram=telegram,
        telegram_approvals=telegram and approvals_possible(settings),
    )


async def kubernetes_check(
    settings: Settings, clients: Clients, reads: ClusterReads
) -> KubernetesCheck:
    namespaces: list[NamespaceCheck] = []
    for namespace in settings.watched_namespaces:
        data = await reads.read(clients.kubernetes, namespace)
        if isinstance(data, KubernetesError):
            namespaces.append(
                NamespaceCheck(
                    namespace=namespace, ok=False, message=problem_message(data), apps=[]
                )
            )
            continue
        names = [deployment.name for deployment in data.deployments]
        count = "1 app" if len(names) == 1 else f"{len(names)} apps"
        namespaces.append(NamespaceCheck(namespace=namespace, ok=True, message=count, apps=names))
    return KubernetesCheck(
        mode=settings.kubernetes_mode,
        ok=bool(namespaces) and all(check.ok for check in namespaces),
        namespaces=namespaces,
    )


async def check_components(
    settings: Settings, clients: Clients, session: Session, reads: ClusterReads
) -> ComponentsResponse:
    kubernetes, metrics = await asyncio.gather(
        kubernetes_check(settings, clients, reads), clients.metrics.check()
    )
    tokens_today = (
        await asyncio.to_thread(tokens_used_today)
        if settings.llm_provider == "openai" and settings.llm_daily_token_budget > 0
        else 0
    )
    real = settings.kubernetes_mode == "real"
    return ComponentsResponse(
        checked_at=datetime.now(UTC),
        kubernetes=kubernetes,
        prometheus=PrometheusCheck(
            ok=metrics.ok,
            message=metrics.message,
            address=without_credentials(settings.prometheus_url) if real else None,
        ),
        llm=llm_check(settings, last_diagnosis_source(session), tokens_today),
        notifications=notifications_check(settings, clients),
        alert_rules=alert_rules(settings),
        alertmanager_snippet=alertmanager_snippet(settings),
    )


@dataclass
class ComponentChecks:
    """The last answer, kept for a few seconds.  One check at a time: requests
    that come meanwhile wait for it instead of making their own."""

    ttl_seconds: float = CACHE_SECONDS
    clock: Callable[[], float] = time.monotonic
    _cached: tuple[float, ComponentsResponse] | None = None
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def get(self, check: Callable[[], Awaitable[ComponentsResponse]]) -> ComponentsResponse:
        async with self._lock:
            if self._cached is not None and self.clock() - self._cached[0] < self.ttl_seconds:
                return self._cached[1]
            answer = await check()
            self._cached = (self.clock(), answer)
            return answer


def get_component_checks(request: Request) -> ComponentChecks:
    checks = getattr(request.app.state, "component_checks", None)
    if not isinstance(checks, ComponentChecks):
        checks = ComponentChecks()
        request.app.state.component_checks = checks
    return checks


ComponentChecksDep = Annotated[ComponentChecks, Depends(get_component_checks)]


@router.get("/health/components", response_model=ComponentsResponse)
async def components(
    settings: SettingsDep,
    clients: ClientsDep,
    session: SessionDep,
    reads: ClusterReadsDep,
    checks: ComponentChecksDep,
) -> ComponentsResponse:
    """The Summoning Circle's checks (spec phase-5-haunted-ui R3)."""
    if clients is None:
        raise HTTPException(status_code=503, detail="Argus is still starting.")
    ready = clients
    return await checks.get(lambda: check_components(settings, ready, session, reads))
