"""collect_evidence node — gathers pod logs and Kubernetes events."""

from __future__ import annotations

import logging

from app.agents.state import AgentState

logger = logging.getLogger(__name__)


async def collect_evidence(state: AgentState) -> AgentState:
    """Collect pod logs and Kubernetes events for the incident.

    In this phase returns fake data.  Real Kubernetes calls arrive in a
    later phase.
    """
    logger.info(
        "collect_evidence: incident_id=%s pod=%s namespace=%s",
        state.get("incident_id"),
        state.get("pod_name"),
        state.get("namespace"),
    )

    fake_logs = (
        "[2026-10-31 00:00:01] INFO  Starting ghost-app...\n"
        "[2026-10-31 00:00:01] ERROR Missing required env var: GHOST_SECRET\n"
        "[2026-10-31 00:00:01] FATAL Exiting with code 1\n"
    )

    fake_events = [
        {
            "reason": "BackOff",
            "message": "Back-off restarting failed container ghost-app",
            "count": 42,
            "type": "Warning",
        },
        {
            "reason": "Pulled",
            "message": "Successfully pulled image ghost-app:latest",
            "count": 1,
            "type": "Normal",
        },
    ]

    return AgentState(logs=fake_logs, events=fake_events)  # type: ignore[return-value]
