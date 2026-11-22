"""Tests for app.integrations.prometheus.

``PrometheusClient`` talks to an ``httpx.MockTransport``; no test opens a
network connection.

Covers:
- The four instant queries, their PromQL, and the parsed values.
- Prometheus down, timing out, answering with an error or with nonsense: the
  result carries a warning and the call never raises.
- A query with no data leaves its metric empty and says so.
- Names from alert labels: only valid Kubernetes names are ever put in a query.
- Namespace guard.
- ``FakeMetricsClient``.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest
from hypothesis import given
from hypothesis import settings as h_settings
from hypothesis import strategies as st

from app.config import Settings
from app.integrations import prometheus
from app.integrations.kubernetes import NamespaceNotWatchedError, is_valid_object_name
from app.integrations.prometheus import (
    FakeMetricsClient,
    MetricsResult,
    PrometheusClient,
    PrometheusError,
    WorkloadMetrics,
    build_queries,
    parse_scalar,
    pod_matcher,
)

WATCHED = ["crypt"]
MIB = 1024 * 1024


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "watched_namespaces": WATCHED,
        "prometheus_url": "http://prometheus.test:9090",
        **overrides,
    }
    return Settings(**values)


def _vector(value: float | str | None) -> dict[str, Any]:
    result = [] if value is None else [{"metric": {}, "value": [1795000000.0, str(value)]}]
    return {"status": "success", "data": {"resultType": "vector", "result": result}}


class Recorder:
    """Mock Prometheus: answers each query by the metric name it contains."""

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        query = request.url.params["query"]
        for metric, answer in self.answers.items():
            if metric in query:
                if isinstance(answer, Exception):
                    raise answer
                if isinstance(answer, httpx.Response):
                    return answer
                return httpx.Response(200, json=_vector(answer))
        return httpx.Response(200, json=_vector(None))

    @property
    def queries(self) -> list[str]:
        return [request.url.params["query"] for request in self.requests]


ALL_GOOD = {
    "container_cpu_usage_seconds_total": 12.5,
    "container_memory_working_set_bytes": 61 * MIB,
    "kube_pod_container_resource_limits": 64 * MIB,
    "kube_pod_container_status_restarts_total": 0.4,
}


def _client(answers: dict[str, Any], **overrides: Any) -> tuple[PrometheusClient, Recorder]:
    recorder = Recorder(answers)
    client = PrometheusClient(_settings(**overrides), transport=httpx.MockTransport(recorder))
    return client, recorder


# ── Successful reads ──────────────────────────────────────────────────────────


class TestGetMetrics:
    @pytest.mark.anyio
    async def test_all_four_metrics(self) -> None:
        client, recorder = _client(ALL_GOOD)
        result = await client.get_metrics("memory-zombie", "crypt")

        assert result == MetricsResult(
            metrics=WorkloadMetrics(
                cpu_usage_millicores=12.5,
                memory_usage_bytes=61 * MIB,
                memory_limit_bytes=64 * MIB,
                restart_rate_per_minute=0.4,
            ),
            warnings=(),
        )
        assert len(recorder.requests) == 4
        assert {r.url.path for r in recorder.requests} == {"/api/v1/query"}
        assert {r.url.host for r in recorder.requests} == {"prometheus.test"}

    @pytest.mark.anyio
    async def test_queries_name_the_namespace_and_exact_pods(self) -> None:
        client, recorder = _client(ALL_GOOD)
        await client.get_metrics(
            "cursed-release",
            "crypt",
            ["cursed-release-65cc7879c5-wkkmj", "cursed-release-78f65f8f47-2jmfm"],
        )
        pods = 'pod=~"cursed-release-65cc7879c5-wkkmj|cursed-release-78f65f8f47-2jmfm"'
        for query in recorder.queries:
            assert 'namespace="crypt"' in query
            assert pods in query

    @pytest.mark.anyio
    async def test_without_pod_names_the_deployment_naming_scheme_is_used(self) -> None:
        client, recorder = _client(ALL_GOOD)
        await client.get_metrics("memory-zombie", "crypt")
        assert all('pod=~"memory-zombie-[a-z0-9]+-[a-z0-9]+"' in q for q in recorder.queries)

    @pytest.mark.anyio
    async def test_query_with_no_data_leaves_the_metric_empty(self) -> None:
        client, _ = _client({**ALL_GOOD, "container_cpu_usage_seconds_total": None})
        result = await client.get_metrics("crash-wraith", "crypt")

        assert result.metrics is not None
        assert result.metrics.cpu_usage_millicores is None
        assert result.metrics.memory_limit_bytes == 64 * MIB
        assert result.warnings == ("Prometheus has no data for: CPU usage.",)

    @pytest.mark.anyio
    async def test_several_empty_metrics_share_one_warning(self) -> None:
        client, _ = _client({"kube_pod_container_resource_limits": 32 * MIB})
        result = await client.get_metrics("crash-wraith", "crypt")

        assert result.metrics == WorkloadMetrics(memory_limit_bytes=32 * MIB)
        assert result.warnings == (
            "Prometheus has no data for: CPU usage, memory usage, restart rate.",
        )

    @pytest.mark.anyio
    async def test_workload_unknown_to_prometheus_has_no_metrics_object(self) -> None:
        client, _ = _client({})
        result = await client.get_metrics("no-such-app", "crypt")
        assert result == MetricsResult(
            metrics=None, warnings=("Prometheus has no metrics for this workload.",)
        )

    @pytest.mark.anyio
    @pytest.mark.parametrize("value", ["NaN", "+Inf", "-Inf"])
    async def test_non_finite_value_counts_as_no_data(self, value: str) -> None:
        client, _ = _client({**ALL_GOOD, "container_cpu_usage_seconds_total": value})
        result = await client.get_metrics("memory-zombie", "crypt")
        assert result.metrics is not None
        assert result.metrics.cpu_usage_millicores is None

    @pytest.mark.anyio
    async def test_url_path_prefix_is_kept(self) -> None:
        client, recorder = _client(ALL_GOOD, prometheus_url="http://gateway.test/prometheus/")
        await client.get_metrics("memory-zombie", "crypt")
        assert {r.url.path for r in recorder.requests} == {"/prometheus/api/v1/query"}


# ── Failures never raise ──────────────────────────────────────────────────────


class TestFailures:
    @pytest.mark.anyio
    async def test_prometheus_unreachable(self) -> None:
        down = httpx.ConnectError("connection refused")
        client, _ = _client(dict.fromkeys(ALL_GOOD, down))
        result = await client.get_metrics("memory-zombie", "crypt")

        assert result.metrics is None
        assert result.warnings == (
            "Prometheus is unavailable (the query failed (ConnectError)); CPU, memory "
            "and restart metrics are missing.",
        )

    @pytest.mark.anyio
    async def test_prometheus_timeout(self) -> None:
        slow = httpx.ReadTimeout("timed out")
        client, _ = _client(dict.fromkeys(ALL_GOOD, slow))
        result = await client.get_metrics("memory-zombie", "crypt")

        assert result.metrics is None
        (warning,) = result.warnings
        assert "timed out" in warning

    @pytest.mark.anyio
    async def test_overall_deadline_is_enforced(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def _never(self: PrometheusClient, queries: dict[str, str]) -> list[Any]:
            await asyncio.sleep(5)
            return []

        client, _ = _client(ALL_GOOD)
        monkeypatch.setattr(PrometheusClient, "_run_queries", _never)
        monkeypatch.setattr(client, "_timeout", 0.01)
        monkeypatch.setattr(prometheus, "_AWAIT_MARGIN_SECONDS", 0.0)

        result = await client.get_metrics("memory-zombie", "crypt")
        assert result.metrics is None
        assert "timed out" in result.warnings[0]

    @pytest.mark.anyio
    async def test_http_error_from_every_query(self) -> None:
        client, _ = _client(dict.fromkeys(ALL_GOOD, httpx.Response(503, text="unavailable")))
        result = await client.get_metrics("memory-zombie", "crypt")
        assert result.metrics is None
        assert "HTTPStatusError" in result.warnings[0]

    @pytest.mark.anyio
    async def test_one_failing_query_keeps_the_others(self) -> None:
        client, _ = _client(
            {**ALL_GOOD, "kube_pod_container_status_restarts_total": httpx.Response(422)}
        )
        result = await client.get_metrics("memory-zombie", "crypt")

        assert result.metrics is not None
        assert result.metrics.restart_rate_per_minute is None
        assert result.metrics.memory_usage_bytes == 61 * MIB
        assert result.warnings == ("Prometheus could not answer the query for: restart rate.",)

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        "body",
        [
            {"status": "error", "errorType": "bad_data", "error": "parse error"},
            {"status": "success"},
            {"status": "success", "data": {"result": "not-a-list"}},
            {"status": "success", "data": {"result": [{"metric": {}}]}},
            {"status": "success", "data": {"result": [{"value": [1, "not-a-number"]}]}},
            ["unexpected"],
        ],
    )
    async def test_malformed_answers_are_failures_not_crashes(self, body: Any) -> None:
        client, _ = _client(dict.fromkeys(ALL_GOOD, httpx.Response(200, json=body)))
        result = await client.get_metrics("memory-zombie", "crypt")
        assert result.metrics is None
        assert len(result.warnings) == 1

    @pytest.mark.anyio
    async def test_answer_that_is_not_json(self) -> None:
        client, _ = _client(dict.fromkeys(ALL_GOOD, httpx.Response(200, text="<html>")))
        result = await client.get_metrics("memory-zombie", "crypt")
        assert result.metrics is None

    @pytest.mark.anyio
    async def test_credentials_in_the_url_never_reach_a_warning(self) -> None:
        down = httpx.ConnectError("could not connect to http://user:hunter2@prometheus.test")
        client, _ = _client(
            dict.fromkeys(ALL_GOOD, down),
            prometheus_url="http://user:hunter2@prometheus.test:9090",
        )
        result = await client.get_metrics("memory-zombie", "crypt")
        assert "hunter2" not in " ".join(result.warnings)


# ── Names are untrusted ───────────────────────────────────────────────────────


class TestNames:
    @pytest.mark.anyio
    @pytest.mark.parametrize(
        "name",
        ['web"} or vector(1) #', "Web", "a b", "", "web\n", 'x",namespace="kube-system'],
    )
    async def test_invalid_deployment_name_sends_no_query(self, name: str) -> None:
        client, recorder = _client(ALL_GOOD)
        result = await client.get_metrics(name, "crypt")

        assert recorder.requests == []
        assert result.metrics is None
        assert "no Prometheus query was sent" in result.warnings[0]

    @pytest.mark.anyio
    async def test_invalid_pod_names_are_dropped(self) -> None:
        client, recorder = _client(ALL_GOOD)
        await client.get_metrics("web", "crypt", ['web-1"} or up', "web-5d4f8c7b9-zx8kq"])
        assert all('pod=~"web-5d4f8c7b9-zx8kq"' in q for q in recorder.queries)

    def test_dots_are_escaped_in_the_pod_expression(self) -> None:
        assert pod_matcher("my.app") == "my\\\\.app-[a-z0-9]+-[a-z0-9]+"
        assert pod_matcher("web", ["web.v2-abc"]) == "web\\\\.v2-abc"

    def test_no_queries_for_an_invalid_namespace(self) -> None:
        assert build_queries("web", 'crypt"}') is None
        assert build_queries("web", "crypt") is not None

    def test_every_metric_has_a_query(self) -> None:
        queries = build_queries("web", "crypt")
        assert queries is not None
        assert set(queries) == set(WorkloadMetrics.__dataclass_fields__)


@h_settings(max_examples=300, deadline=None)
@given(
    name=st.text(max_size=40),
    namespace=st.text(max_size=20),
    pods=st.lists(st.text(max_size=30), max_size=3),
)
def test_only_valid_names_ever_reach_a_query(name: str, namespace: str, pods: list[str]) -> None:
    """For ANY strings, a query is built only from valid Kubernetes names.

    Valid names contain nothing but ``[a-z0-9.-]``, so a query built from them
    cannot close its string or add a matcher.
    """
    queries = build_queries(name, namespace, pods)
    if queries is None:
        return
    assert is_valid_object_name(namespace)
    assert is_valid_object_name(name) or any(is_valid_object_name(p) for p in pods)
    allowed = set("abcdefghijklmnopqrstuvwxyz0123456789.-|\\[]+")
    for query in queries.values():
        assert query.count('"') % 2 == 0
        matcher = query.split('pod=~"', 1)[1].split('"', 1)[0]
        assert set(matcher) <= allowed
        assert f'namespace="{namespace}"' in query


# ── parse_scalar ──────────────────────────────────────────────────────────────


class TestParseScalar:
    def test_value(self) -> None:
        assert parse_scalar(_vector(3.5)) == 3.5

    def test_empty_result_is_none(self) -> None:
        assert parse_scalar(_vector(None)) is None

    def test_error_status_raises(self) -> None:
        with pytest.raises(PrometheusError):
            parse_scalar({"status": "error", "error": "bad"})


# ── Guard and fake ────────────────────────────────────────────────────────────


class TestGuardAndFake:
    @pytest.mark.anyio
    async def test_unwatched_namespace_is_refused_without_a_request(self) -> None:
        client, recorder = _client(ALL_GOOD)
        with pytest.raises(NamespaceNotWatchedError):
            await client.get_metrics("coredns", "kube-system")
        assert recorder.requests == []

    @pytest.mark.anyio
    async def test_fake_metrics_for_the_victims(self) -> None:
        fake = FakeMetricsClient(Settings(watched_namespaces=WATCHED))
        zombie = await fake.get_metrics("memory-zombie", "crypt")
        assert zombie.warnings == ()
        assert zombie.metrics is not None
        assert zombie.metrics.memory_limit_bytes == 64 * MIB
        assert zombie.metrics.memory_usage_bytes is not None
        assert zombie.metrics.memory_usage_bytes / zombie.metrics.memory_limit_bytes > 0.9

    @pytest.mark.anyio
    async def test_fake_knows_nothing_about_other_workloads(self) -> None:
        fake = FakeMetricsClient(Settings(watched_namespaces=WATCHED))
        assert await fake.get_metrics("some-other-app", "crypt") == MetricsResult()

    @pytest.mark.anyio
    async def test_fake_applies_the_namespace_guard(self) -> None:
        fake = FakeMetricsClient(Settings(watched_namespaces=WATCHED))
        with pytest.raises(NamespaceNotWatchedError):
            await fake.get_metrics("memory-zombie", "default")
