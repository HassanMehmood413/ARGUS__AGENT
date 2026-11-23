"""Builds the clients Argus uses: the cluster, its metrics, the LLM, and the notifier.

``KUBERNETES_MODE`` decides the first two at once:

- ``fake`` (default): ``FakeKubernetesClient`` and ``FakeMetricsClient``.
  Built-in demo data, no network, no cluster.
- ``real``: ``RealKubernetesClient`` and ``PrometheusClient``.

``LLM_PROVIDER`` decides the third: ``FakeLLM`` (default, the pattern rules,
no network) or ``OpenAIProvider``.  Building it checks the key against the
endpoint, so a bad key stops the application at startup.

The notifier sends to the channels in ``NOTIFY_SLACK_WEBHOOK_URL`` and
``NOTIFY_WEBHOOK_URL``; with neither set it sends nothing.

The application builds one ``Clients`` object at startup and hands it to every
agent run, next to the ``Settings`` object it was built from.  Code below the
entry points uses the clients it is given and never builds its own.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.config import Settings
from app.integrations.kubernetes import KubernetesClient
from app.integrations.kubernetes_fake import FakeKubernetesClient
from app.integrations.llm import FakeLLM, LLMProvider, get_llm_provider
from app.integrations.notify import Notifier
from app.integrations.prometheus import FakeMetricsClient, MetricsClient, PrometheusClient


@dataclass(frozen=True)
class Clients:
    """The clients of one application instance."""

    kubernetes: KubernetesClient
    metrics: MetricsClient
    llm: LLMProvider = field(default_factory=FakeLLM)
    """``build_clients`` always sets it from the settings; the default keeps a
    hand-built ``Clients`` (in tests) offline."""

    notifier: Notifier | None = None
    """``build_clients`` sets it from the settings; without one the runner
    builds a notifier for the settings of the run."""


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
    """Build every client for *settings*."""
    return Clients(
        kubernetes=get_kubernetes_client(settings),
        metrics=get_metrics_client(settings),
        llm=get_llm_provider(settings),
        notifier=Notifier(settings),
    )
