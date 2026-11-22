"""Tests for app.integrations.clients: which clients KUBERNETES_MODE selects."""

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
from app.integrations.prometheus import FakeMetricsClient, PrometheusClient


def test_default_clients_are_both_fake() -> None:
    """The defaults need no cluster and no network."""
    clients = build_clients(Settings())
    assert isinstance(clients, Clients)
    assert isinstance(clients.kubernetes, FakeKubernetesClient)
    assert isinstance(clients.metrics, FakeMetricsClient)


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
