"""Tests for app.integrations.clients: which clients KUBERNETES_MODE and
LLM_PROVIDER select."""

from __future__ import annotations

import pytest

from app.config import Settings
from app.integrations import kubernetes_real
from app.integrations.clients import (
    Clients,
    build_clients,
    get_kubernetes_client,
    get_metrics_client,
)
from app.integrations.kubernetes_fake import FakeKubernetesClient
from app.integrations.kubernetes_real import RealKubernetesClient
from app.integrations.llm import FakeLLM, OpenAIProvider
from app.integrations.prometheus import FakeMetricsClient, PrometheusClient


def test_default_clients_are_both_fake() -> None:
    """The defaults need no cluster and no network."""
    clients = build_clients(Settings())
    assert isinstance(clients, Clients)
    assert isinstance(clients.kubernetes, FakeKubernetesClient)
    assert isinstance(clients.metrics, FakeMetricsClient)
    assert isinstance(clients.llm, FakeLLM)


def test_the_llm_is_built_once_with_the_other_clients() -> None:
    settings = Settings(llm_provider="openai", openai_api_key="test-key-not-a-real-key")  # type: ignore[arg-type]
    clients = build_clients(settings)
    assert isinstance(clients.llm, OpenAIProvider)
    assert clients.llm.model == settings.openai_model


def test_a_bad_key_stops_the_clients_from_being_built() -> None:
    settings = Settings(llm_provider="openai", openai_api_key="sk-or-not-a-real-key")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="holds an OpenRouter key"):
        build_clients(settings)


def test_a_hand_built_clients_object_stays_offline() -> None:
    clients = Clients(
        kubernetes=FakeKubernetesClient(Settings()), metrics=FakeMetricsClient(Settings())
    )
    assert isinstance(clients.llm, FakeLLM)


def test_real_mode_selects_both_real_clients(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(kubernetes_real, "load_api_client", lambda settings: object())
    clients = build_clients(Settings(kubernetes_mode="real"))
    assert isinstance(clients.kubernetes, RealKubernetesClient)
    assert isinstance(clients.metrics, PrometheusClient)


def test_each_factory_follows_the_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(kubernetes_real, "load_api_client", lambda settings: object())
    fake, real = Settings(), Settings(kubernetes_mode="real")

    assert isinstance(get_kubernetes_client(fake), FakeKubernetesClient)
    assert isinstance(get_kubernetes_client(real), RealKubernetesClient)
    assert isinstance(get_metrics_client(fake), FakeMetricsClient)
    assert isinstance(get_metrics_client(real), PrometheusClient)


def test_clients_share_the_settings_they_were_built_from() -> None:
    settings = Settings(watched_namespaces=["crypt"])
    clients = build_clients(settings)
    assert clients.kubernetes._settings is settings
    assert clients.metrics._settings is settings


def test_clients_object_is_immutable() -> None:
    clients = build_clients(Settings())
    with pytest.raises(AttributeError):
        clients.kubernetes = FakeKubernetesClient(Settings())  # type: ignore[misc]
