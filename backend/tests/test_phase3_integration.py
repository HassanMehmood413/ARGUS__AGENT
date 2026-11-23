"""Phase 3 integration: every victim through the whole application.

The application runs in real mode on the recorded kind cluster
(``tests.kube_fixtures``), behind the real HTTP layer, graph and database, as
in the Phase 2 integration tests.  What is new is the LLM: the real
``OpenAIProvider`` and the real OpenAI SDK, on a mock transport that replays
the answers ``scripts/record_llm_fixtures.py`` recorded from
openai/gpt-4o-mini through OpenRouter (``tests/fixtures/llm/``).

Journeys (the Phase 3 exit criteria, on recorded data):
1. memory-zombie: out of memory; set_memory_limit 64Mi → 128Mi waits for
   approval.  (One recorded answer wrote "128Mi}]," as the value; the
   guardrails set the step limit and say so: fixtures/llm/quirks/.)
2. cursed-release: bad release; rollback_deployment waits for approval.
3. crash-wraith: escalated with no fix; the reason says the app exits by itself
   and a restart cannot help.
4. frozen-specter: hung process; restart_deployment applied by itself (dry run),
   although the alert is critical.
5. Each incident names the model and the prompt version and has one
   llm_called event per call, within MAX_LLM_CALLS_PER_INCIDENT.
6. Every call refused (401), or another failure: the same outcomes from the
   fallback, except that the restart of frozen-specter waits for approval;
   each incident says the LLM gave no usable answer, and no provider text is
   stored anywhere.
7. With FakeLLM (the built-in rules): the same outcomes.

No test opens a network connection (``_no_network`` in conftest.py).
"""

from __future__ import annotations

import dataclasses
import json
import re
from collections.abc import Generator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.config import Settings
from app.integrations.clients import Clients
from app.integrations.llm import FakeLLM, LLMProvider, OpenAIProvider
from app.main import create_app
from tests import kube_fixtures as kf
from tests.test_phase2_integration import Cluster, _alert, _incident, _notify

FIXTURES = Path(__file__).parent / "fixtures" / "llm"
MODEL = "openai/gpt-4o-mini"
APP_CAUSED = (
    "crash-wraith exits by itself with code 1; a restart cannot help. The cause is in the "
    "application or its configuration, so a human has to fix it."
)
LEAK = "PROVIDER-TEXT-MUST-NOT-LEAK"

# Victim → (alert, pod, severity), as the rules in cluster/monitoring/ send them.
ALERTS: dict[str, tuple[str, str, str]] = {
    "memory-zombie": ("ArgusContainerOOMKilled", kf.ZOMBIE_POD, "critical"),
    "cursed-release": ("ArgusContainerImagePullFailed", kf.CURSED_BROKEN_POD, "warning"),
    "crash-wraith": ("ArgusContainerCrashLooping", kf.WRAITH_POD, "critical"),
    "frozen-specter": ("ArgusContainerNotResponding", kf.SPECTER_POD, "critical"),
}


class RecordedLLM:
    """Answers every request like the real API did, or with one failure fixture."""

    def __init__(self, failure: str | None = None, answers: dict[str, Path] | None = None) -> None:
        self.failure = (
            json.loads((FIXTURES / "failures" / failure).read_text()) if failure else None
        )
        self.answers = answers or {}
        self.requests: list[str] = []

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        user = json.loads(request.content)["messages"][1]["content"]
        match = re.match(r"Incident: Deployment (\S+) in namespace", user)
        assert match is not None, "every prompt starts by naming the Deployment"
        self.requests.append(match.group(1))
        if self.failure is not None:
            return httpx2.Response(self.failure["status"], json=self.failure["body"])
        path = self.answers.get(match.group(1), FIXTURES / f"{match.group(1)}.json")
        return httpx2.Response(200, json=json.loads(path.read_text()))

    def provider(self) -> OpenAIProvider:
        settings = Settings(
            llm_provider="openai",
            openai_api_key="test-key-not-a-real-key",  # type: ignore[arg-type]
            openai_model=MODEL,
        )
        provider = OpenAIProvider(
            settings, http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(self.handler))
        )
        provider.retry_delay_seconds = 0.0
        return provider


@pytest.fixture()
def cluster() -> Cluster:
    return Cluster()


def _start(
    llm: LLMProvider,
    cluster: Cluster,
    tmp_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> TestClient:
    settings = tmp_settings.model_copy(
        update={
            "kubernetes_mode": "real",
            "watched_namespaces": [kf.NAMESPACE],
            "prometheus_url": "http://prometheus.test:9090",
        }
    )

    def build_clients(app_settings: Settings) -> Clients:
        return dataclasses.replace(cluster.clients(app_settings), llm=llm)

    monkeypatch.setattr("app.main.build_clients", build_clients)
    return TestClient(create_app(settings))


@pytest.fixture()
def app_with(
    db_engine: Engine,
    tmp_settings: Settings,
    cluster: Cluster,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[Any, None, None]:
    """Start the application with a given LLM provider."""
    clients: list[TestClient] = []

    def _with(llm: LLMProvider) -> TestClient:
        client = _start(llm, cluster, tmp_settings, monkeypatch)
        client.__enter__()
        clients.append(client)
        return client

    yield _with
    for client in clients:
        client.__exit__(None, None, None)


def _investigate_all(client: TestClient) -> dict[str, dict[str, Any]]:
    incidents: dict[str, dict[str, Any]] = {}
    for victim, (alertname, pod, severity) in ALERTS.items():
        (incident_id,) = _notify(client, _alert(alertname, pod, severity))["created"]
        incidents[victim] = _incident(client, incident_id)
    return incidents


def _events(client: TestClient, incident_id: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = client.get(f"/api/v1/incidents/{incident_id}/events").json()
    return events


def _outcome(incident: dict[str, Any]) -> tuple[str, str | None, dict[str, Any] | None]:
    actions = incident["diagnosis"]["proposedActions"]
    return (
        incident["status"],
        incident["proposedAction"],
        actions[0]["parameters"] if actions else None,
    )


# ── 1–5: the recorded answers of the real model ───────────────────────────────


def test_the_recorded_answers_give_the_expected_outcomes(app_with: Any) -> None:
    llm = RecordedLLM()
    client = app_with(llm.provider())
    incidents = _investigate_all(client)

    assert _outcome(incidents["memory-zombie"]) == (
        "awaiting_approval",
        "set_memory_limit",
        {"container": "app", "memory_limit": "128Mi"},
    )
    assert _outcome(incidents["cursed-release"]) == (
        "awaiting_approval",
        "rollback_deployment",
        {"revision": 1},
    )
    assert _outcome(incidents["crash-wraith"]) == ("escalated", None, None)
    assert incidents["crash-wraith"]["diagnosis"]["escalationReason"] == APP_CAUSED
    assert _outcome(incidents["frozen-specter"]) == ("resolved", "restart_deployment", {})
    assert incidents["frozen-specter"]["severity"] == "critical"
    assert incidents["frozen-specter"]["decision"] is None
    assert (
        "would restart_deployment frozen-specter in crypt" in incidents["frozen-specter"]["report"]
    )

    # One call per incident; no retry was needed.
    assert sorted(llm.requests) == sorted(ALERTS)


def test_the_guardrails_repair_the_value_the_model_mangled(app_with: Any) -> None:
    """A real answer of gpt-4o-mini (prompt v2), twice in a row: memory_limit
    "128Mi}],".  The value cannot be read, so the step limit is used."""
    mangled = FIXTURES / "quirks" / "memory-zombie-mangled-limit.json"
    raw = json.loads(mangled.read_text())
    assert '"memory_limit":"128Mi}],"' in raw["choices"][0]["message"]["content"]

    client = app_with(RecordedLLM(answers={"memory-zombie": mangled}).provider())
    alertname, pod, severity = ALERTS["memory-zombie"]
    (incident_id,) = _notify(client, _alert(alertname, pod, severity))["created"]
    diagnosis = _incident(client, incident_id)["diagnosis"]

    assert diagnosis["proposedActions"][0]["parameters"]["memory_limit"] == "128Mi"
    assert diagnosis["guardrailNotes"] == [
        "Changed set_memory_limit: memory limit set to 128Mi: '128Mi}],' was proposed, "
        "which is not an increase over the current 64Mi."
    ]


def test_each_incident_says_who_diagnosed_and_records_its_calls(app_with: Any) -> None:
    client = app_with(RecordedLLM().provider())
    for incident in _investigate_all(client).values():
        diagnosis = incident["diagnosis"]
        assert (diagnosis["source"], diagnosis["model"]) == ("llm", MODEL)
        assert diagnosis["promptVersion"] == "diagnosis.v4"

        calls = [e["payload"] for e in _events(client, incident["id"]) if e["type"] == "llm_called"]
        assert [(call["attempt"], call["outcome"]) for call in calls] == [(1, "ok")]
        assert calls[0]["model"] == MODEL
        assert calls[0]["input_tokens"] > 1000 and calls[0]["output_tokens"] > 50


# ── 6: the LLM gives no usable answer ─────────────────────────────────────────


@pytest.mark.parametrize(
    ("failure", "kind", "calls"),
    [
        ("unauthorized.json", "auth", 1),
        ("rate_limited.json", "rate_limit", 2),
        ("server_error.json", "server_error", 2),
        ("refusal.json", "refusal", 1),
        ("cut_off.json", "truncated", 1),
        ("invalid_structure.json", "invalid_output", 1),
    ],
)
def test_without_a_usable_answer_the_rules_stand_in(
    app_with: Any, failure: str, kind: str, calls: int
) -> None:
    llm = RecordedLLM(failure)
    client = app_with(llm.provider())
    incidents = _investigate_all(client)

    assert _outcome(incidents["memory-zombie"])[:2] == ("awaiting_approval", "set_memory_limit")
    assert _outcome(incidents["cursed-release"])[:2] == ("awaiting_approval", "rollback_deployment")
    assert _outcome(incidents["crash-wraith"]) == ("escalated", None, None)
    # The one difference: a fallback fix is never applied by itself.
    assert _outcome(incidents["frozen-specter"]) == (
        "awaiting_approval",
        "restart_deployment",
        {},
    )

    for incident in incidents.values():
        assert incident["diagnosis"]["source"] == "fallback"
        assert incident["diagnosis"]["reasoning"].startswith(
            f"The LLM gave no usable answer ({kind}"
        )
        events = _events(client, incident["id"])
        outcomes = [e["payload"]["outcome"] for e in events if e["type"] == "llm_called"]
        assert outcomes == [kind] * calls
        assert LEAK not in json.dumps(events) + json.dumps(incident)

    assert len(llm.requests) == calls * len(ALERTS)


# ── 7: the built-in rules ─────────────────────────────────────────────────────


def test_the_built_in_rules_give_the_same_outcomes(app_with: Any) -> None:
    client = app_with(FakeLLM())
    incidents = _investigate_all(client)

    assert _outcome(incidents["memory-zombie"]) == (
        "awaiting_approval",
        "set_memory_limit",
        {"container": "app", "memory_limit": "128Mi"},
    )
    assert _outcome(incidents["cursed-release"])[:2] == ("awaiting_approval", "rollback_deployment")
    assert _outcome(incidents["crash-wraith"]) == ("escalated", None, None)
    assert incidents["crash-wraith"]["diagnosis"]["escalationReason"] == APP_CAUSED
    assert _outcome(incidents["frozen-specter"]) == ("resolved", "restart_deployment", {})
    for incident in incidents.values():
        assert incident["diagnosis"]["source"] == "rules"
        assert [e for e in _events(client, incident["id"]) if e["type"] == "llm_called"] == []


def test_healthy_ghost_needs_no_fix(app_with: Any) -> None:
    client = app_with(FakeLLM())
    (incident_id,) = _notify(client, _alert("ArgusContainerNotResponding", kf.GHOST_POD))["created"]
    incident = _incident(client, incident_id)

    assert incident["status"] == "resolved"
    assert incident["proposedAction"] is None
    assert "No problem found" in incident["report"]
