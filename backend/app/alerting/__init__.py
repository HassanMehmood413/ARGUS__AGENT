"""The Prometheus alert rules that call Argus, for the namespaces it watches.

The rules live once, in ``argus-alert-rules.yaml`` next to this module, with
``__NAMESPACES__`` where the namespaces go. ``alert_rules`` fills them in; the
Summoning Circle (``GET /api/v1/health/components``) offers the result to copy,
next to the Alertmanager configuration (``app.api.status.alertmanager_snippet``)
that sends exactly these alerts to Argus. The demo cluster's rules
(``cluster/monitoring/argus-alert-rules.yaml``) are the same rules for namespace
crypt; a test keeps the two equal.
"""

from __future__ import annotations

from pathlib import Path

from app.config import Settings

__all__ = ["ALERT_PREFIX", "NAMESPACES_PLACEHOLDER", "alert_rules", "namespaces_pattern"]

TEMPLATE = (Path(__file__).parent / "argus-alert-rules.yaml").read_text(encoding="utf-8")
NAMESPACES_PLACEHOLDER = "__NAMESPACES__"
ALERT_PREFIX = "Argus"
"""Every rule's alert name starts with this; Alertmanager routes only these to Argus."""

UNSET = "<namespace>"


def namespaces_pattern(settings: Settings) -> str:
    """The watched namespaces as one pattern (``shop|cart``), or a placeholder to
    replace when Argus watches none. Namespace names are checked at startup, so
    they hold nothing but lowercase letters, digits and dashes."""
    return "|".join(settings.watched_namespaces) or UNSET


def alert_rules(settings: Settings) -> str:
    """The PrometheusRule for the watched namespaces, ready to apply."""
    return TEMPLATE.replace(NAMESPACES_PLACEHOLDER, namespaces_pattern(settings))
