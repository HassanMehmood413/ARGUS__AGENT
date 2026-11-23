"""Prometheus integration: CPU, memory and restart metrics for one Deployment.

``MetricsClient`` is the interface.  ``PrometheusClient`` queries the
Prometheus HTTP API; ``FakeMetricsClient`` returns built-in numbers for the
five demo victims.  ``KUBERNETES_MODE`` selects between them together with the
Kubernetes client (see ``app.integrations.clients``).

Metrics are extra context, never a precondition.  ``get_metrics`` does not
raise for anything Prometheus does or fails to do: a query that fails, times
out or returns nothing leaves its metric empty and adds a warning, and the
investigation continues with what Kubernetes reported.

Names come from alert labels, so they are checked before they are put into a
query; a name that is not a valid Kubernetes object name is never sent.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, final

import httpx

from app.config import Settings
from app.integrations.kubernetes import NamespaceNotWatchedError, is_valid_object_name

logger = logging.getLogger(__name__)

# Seconds added to the query timeout before the awaiting side gives up.
_AWAIT_MARGIN_SECONDS = 2.0

# The Summoning Circle's question to Prometheus may take this long at most.
_CHECK_TIMEOUT_SECONDS = 3.0

_MIB = 1024 * 1024


# ── Data shapes ───────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class WorkloadMetrics:
    """Metrics summed over the pods of one Deployment.  None means "no data"."""

    cpu_usage_millicores: float | None = None
    memory_usage_bytes: float | None = None
    memory_limit_bytes: float | None = None
    restart_rate_per_minute: float | None = None


@dataclass(frozen=True)
class MetricsResult:
    """What a metrics read produced.

    ``metrics`` is None when nothing at all could be read.  ``warnings`` names
    what is missing and why, in words a human can act on.
    """

    metrics: WorkloadMetrics | None = None
    warnings: tuple[str, ...] = ()


# One entry per metric: field name, human label, PromQL template.
_QUERIES: tuple[tuple[str, str, str], ...] = (
    (
        "cpu_usage_millicores",
        "CPU usage",
        "sum(rate(container_cpu_usage_seconds_total"
        '{{namespace="{ns}",pod=~"{pods}",container!="",container!="POD"}}[5m])) * 1000',
    ),
    (
        "memory_usage_bytes",
        "memory usage",
        "sum(container_memory_working_set_bytes"
        '{{namespace="{ns}",pod=~"{pods}",container!="",container!="POD"}})',
    ),
    (
        "memory_limit_bytes",
        "memory limit",
        "sum(kube_pod_container_resource_limits"
        '{{namespace="{ns}",pod=~"{pods}",resource="memory"}})',
    ),
    (
        "restart_rate_per_minute",
        "restart rate",
        "sum(increase(kube_pod_container_status_restarts_total"
        '{{namespace="{ns}",pod=~"{pods}"}}[5m])) / 5',
    ),
)


def _regex_literal(name: str) -> str:
    """*name* as a regular expression inside a PromQL string.

    A valid object name contains only ``[a-z0-9.-]``; the dot is the one
    character with a meaning in a regular expression.  The backslash is
    doubled because PromQL unescapes the string before compiling it.
    """
    return name.replace(".", "\\\\.")


def pod_matcher(deployment_name: str, pod_names: Sequence[str] = ()) -> str | None:
    """Regular expression matching the pods of a Deployment, or None.

    Exact pod names are used when they are known.  Without them the pods are
    recognised by the naming scheme of a Deployment
    (``<deployment>-<hash>-<suffix>``).  Returns None when no safe expression
    can be built, in which case nothing is queried.
    """
    names = [name for name in pod_names if is_valid_object_name(name)]
    if names:
        return "|".join(_regex_literal(name) for name in names)
    if is_valid_object_name(deployment_name):
        return f"{_regex_literal(deployment_name)}-[a-z0-9]+-[a-z0-9]+"
    return None


def build_queries(
    deployment_name: str, namespace: str, pod_names: Sequence[str] = ()
) -> dict[str, str] | None:
    """PromQL per metric field, or None when the names are not safe to query."""
    pods = pod_matcher(deployment_name, pod_names)
    if pods is None or not is_valid_object_name(namespace):
        return None
    return {field: template.format(ns=namespace, pods=pods) for field, _, template in _QUERIES}


@dataclass(frozen=True)
class MetricsCheck:
    """Whether the metrics source answers, in words a person can act on."""

    ok: bool
    message: str


# ── Interface ─────────────────────────────────────────────────────────────────


class MetricsClient(ABC):
    """Source of workload metrics.  Applies the namespace guard to every read."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def check(self) -> MetricsCheck:
        """Ask the metrics source the cheapest question there is, for the
        Summoning Circle.  Never raises.  A client without a source to ask
        says so."""
        return MetricsCheck(ok=True, message="No metrics source to check.")

    @final
    async def get_metrics(
        self, deployment_name: str, namespace: str, pod_names: Sequence[str] = ()
    ) -> MetricsResult:
        """Return the metrics of *deployment_name*.

        Raises ``NamespaceNotWatchedError`` for an unwatched namespace and
        nothing else: every other problem is reported in the result's warnings.
        """
        if namespace not in self._settings.watched_namespaces:
            raise NamespaceNotWatchedError(namespace, self._settings.watched_namespaces)
        return await self._get_metrics(deployment_name, namespace, pod_names)

    @abstractmethod
    async def _get_metrics(
        self, deployment_name: str, namespace: str, pod_names: Sequence[str]
    ) -> MetricsResult: ...


# ── Prometheus ────────────────────────────────────────────────────────────────


class PrometheusError(Exception):
    """A Prometheus query did not produce a usable answer."""


def _why(exc: BaseException) -> str:
    """A failed check in words, from the kind of failure only: an error's own
    text can contain the URL, and a URL can contain credentials."""
    if isinstance(exc, httpx.TimeoutException):
        return f"no answer within {_CHECK_TIMEOUT_SECONDS:g} s"
    if isinstance(exc, httpx.ConnectError):
        return "it could not be reached"
    if isinstance(exc, httpx.HTTPStatusError):
        return f"it answered HTTP {exc.response.status_code}"
    if isinstance(exc, PrometheusError | ValueError):
        return "its answer was not a query result"
    return f"the request failed ({type(exc).__name__})"


def parse_scalar(payload: Any) -> float | None:
    """Value of an instant-query response, or None when it has no data.

    Raises ``PrometheusError`` when the response is not a successful query
    result.
    """
    if not isinstance(payload, dict) or payload.get("status") != "success":
        raise PrometheusError("the response is not a successful query result")
    data = payload.get("data")
    result = data.get("result") if isinstance(data, dict) else None
    if not isinstance(result, list):
        raise PrometheusError("the response has no result list")
    if not result:
        return None
    try:
        value = float(result[0]["value"][1])
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise PrometheusError("the response has no readable value") from exc
    return value if math.isfinite(value) else None


class PrometheusClient(MetricsClient):
    """Reads metrics with instant queries against ``PROMETHEUS_URL``."""

    def __init__(
        self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        """*transport* replaces the network in tests."""
        super().__init__(settings)
        self._base_url = settings.prometheus_url
        self._timeout = float(settings.prometheus_timeout_seconds)
        self._transport = transport

    async def _query(self, http: httpx.AsyncClient, query: str) -> float | None:
        response = await http.get("/api/v1/query", params={"query": query})
        response.raise_for_status()
        return parse_scalar(response.json())

    async def check(self) -> MetricsCheck:
        """One query that always has an answer (``vector(1)``), timed."""
        started = time.monotonic()
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url,
                timeout=min(self._timeout, _CHECK_TIMEOUT_SECONDS),
                transport=self._transport,
            ) as http:
                await self._query(http, "vector(1)")
        except (httpx.HTTPError, PrometheusError, ValueError, OSError) as exc:
            logger.warning("Prometheus check failed: %s", type(exc).__name__)
            return MetricsCheck(ok=False, message=f"Prometheus did not answer: {_why(exc)}.")
        elapsed_ms = round((time.monotonic() - started) * 1000)
        return MetricsCheck(ok=True, message=f"Answered in {elapsed_ms} ms.")

    async def _run_queries(self, queries: dict[str, str]) -> list[float | None | BaseException]:
        async with httpx.AsyncClient(
            base_url=self._base_url, timeout=self._timeout, transport=self._transport
        ) as http:
            return await asyncio.gather(
                *(self._query(http, query) for query in queries.values()),
                return_exceptions=True,
            )

    async def _get_metrics(
        self, deployment_name: str, namespace: str, pod_names: Sequence[str]
    ) -> MetricsResult:
        queries = build_queries(deployment_name, namespace, pod_names)
        if queries is None:
            return MetricsResult(
                warnings=(
                    f"Metrics were not read: '{deployment_name}' is not a valid "
                    "Kubernetes name, so no Prometheus query was sent.",
                )
            )

        try:
            outcomes = await asyncio.wait_for(
                self._run_queries(queries), timeout=self._timeout + _AWAIT_MARGIN_SECONDS
            )
        except Exception as exc:  # noqa: BLE001 - metrics must never stop an investigation
            return self._unavailable(exc)

        failures = [o for o in outcomes if isinstance(o, BaseException)]
        if len(failures) == len(outcomes):
            return self._unavailable(failures[0])

        labels = {field: label for field, label, _ in _QUERIES}
        values: dict[str, float | None] = {}
        failed: list[str] = []
        empty: list[str] = []
        for field, outcome in zip(queries, outcomes, strict=True):
            if isinstance(outcome, BaseException):
                failed.append(labels[field])
                values[field] = None
            else:
                values[field] = outcome
                if outcome is None:
                    empty.append(labels[field])

        if not failed and len(empty) == len(queries):
            return MetricsResult(
                warnings=("Prometheus has no metrics for this workload.",)
            )

        warnings: list[str] = []
        if failed:
            # The exception text can contain the URL, which may hold credentials.
            logger.warning(
                "Prometheus queries failed for %s/%s: %s",
                namespace,
                deployment_name,
                sorted({type(f).__name__ for f in failures}),
            )
            warnings.append(f"Prometheus could not answer the query for: {', '.join(failed)}.")
        if empty:
            warnings.append(f"Prometheus has no data for: {', '.join(empty)}.")
        return MetricsResult(metrics=WorkloadMetrics(**values), warnings=tuple(warnings))

    def _unavailable(self, exc: BaseException) -> MetricsResult:
        # Only the error class is reported: its text can contain the URL.
        reason = "timed out" if isinstance(exc, TimeoutError | httpx.TimeoutException) else (
            f"failed ({type(exc).__name__})"
        )
        logger.warning("Prometheus is unavailable: %s", type(exc).__name__)
        return MetricsResult(
            warnings=(
                f"Prometheus is unavailable (the query {reason}); CPU, memory and "
                "restart metrics are missing.",
            )
        )


# ── Fake ──────────────────────────────────────────────────────────────────────

_FAKE_METRICS: dict[str, WorkloadMetrics] = {
    "healthy-ghost": WorkloadMetrics(
        cpu_usage_millicores=2.0,
        memory_usage_bytes=6 * _MIB,
        memory_limit_bytes=32 * _MIB,
        restart_rate_per_minute=0.0,
    ),
    "memory-zombie": WorkloadMetrics(
        cpu_usage_millicores=38.0,
        memory_usage_bytes=61 * _MIB,
        memory_limit_bytes=64 * _MIB,
        restart_rate_per_minute=0.2,
    ),
    "crash-wraith": WorkloadMetrics(
        cpu_usage_millicores=1.0,
        memory_usage_bytes=1 * _MIB,
        memory_limit_bytes=32 * _MIB,
        restart_rate_per_minute=0.2,
    ),
    # Two pods: the healthy revision is running, the new one never started.
    "cursed-release": WorkloadMetrics(
        cpu_usage_millicores=1.0,
        memory_usage_bytes=3 * _MIB,
        memory_limit_bytes=64 * _MIB,
        restart_rate_per_minute=0.0,
    ),
    # Stopped, so it uses no CPU at all; it has never restarted.
    "frozen-specter": WorkloadMetrics(
        cpu_usage_millicores=0.0,
        memory_usage_bytes=1 * _MIB,
        memory_limit_bytes=32 * _MIB,
        restart_rate_per_minute=0.0,
    ),
}


class FakeMetricsClient(MetricsClient):
    """Built-in metrics for the demo victims.  Never opens a network connection.

    A workload it does not know has no metrics and no warning, as if no
    metrics source were configured.
    """

    async def _get_metrics(
        self, deployment_name: str, namespace: str, pod_names: Sequence[str]
    ) -> MetricsResult:
        return MetricsResult(metrics=_FAKE_METRICS.get(deployment_name))

    async def check(self) -> MetricsCheck:
        return MetricsCheck(ok=True, message="Built-in demo metrics: no Prometheus is read.")
