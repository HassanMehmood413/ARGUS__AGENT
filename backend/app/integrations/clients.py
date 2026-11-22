"""Builds the clients Argus uses to look at a cluster.

``KUBERNETES_MODE`` decides both at once:

- ``fake`` (default): ``FakeKubernetesClient`` and ``FakeMetricsClient``.
  Built-in demo data, no network, no cluster.
- ``real``: ``RealKubernetesClient`` and ``PrometheusClient``.

The application builds one ``Clients`` object at startup and hands it to every
agent run, next to the ``Settings`` object it was built from.  Code below the
entry points uses the clients it is given and never builds its own.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.config import Settings
from app.integrations.kubernetes import KubernetesClient
from app.integrations.kubernetes_fake import FakeKubernetesClient
from app.integrations.prometheus import FakeMetricsClient, MetricsClient, PrometheusClient


@dataclass(frozen=True)
class Clients:
    """The cluster-facing clients of one application instance."""

    kubernetes: KubernetesClient
    metrics: MetricsClient


def get_kubernetes_client(settings: Settings) -> KubernetesClient:
    """Return the Kubernetes client for ``settings.kubernetes_mode``.

    Building the real client loads the cluster credentials and raises
    ``KubernetesConfigError`` when there are none.
    """
    if settings.kubernetes_mode == "real":
        # Imported here so that fake mode never loads the Kubernetes package.
        from app.integrations.kubernetes_real import RealKubernetesClient

        return RealKubernetesClient(settings)
    return FakeKubernetesClient(settings)


def get_metrics_client(settings: Settings) -> MetricsClient:
    """Return the metrics client for ``settings.kubernetes_mode``."""
    if settings.kubernetes_mode == "real":
        return PrometheusClient(settings)
    return FakeMetricsClient(settings)


def build_clients(settings: Settings) -> Clients:
    """Build both clients for *settings*."""
    return Clients(
        kubernetes=get_kubernetes_client(settings),
        metrics=get_metrics_client(settings),
    )
