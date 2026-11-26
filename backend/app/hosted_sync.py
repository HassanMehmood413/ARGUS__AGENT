"""Report limited cluster status to the workspace that created this installation."""

import asyncio
import logging
from contextlib import contextmanager

import httpx
from sqlmodel import col, select

from app.api.apps import ClusterReads, list_apps
from app.api.schemas import IncidentResponse
from app.config import Settings
from app.db.models import Incident, IncidentStatus
from app.db.session import get_session
from app.integrations.clients import Clients
from app.integrations.redaction import redact_secrets

logger = logging.getLogger(__name__)


async def snapshot(settings: Settings, clients: Clients, reads: ClusterReads) -> dict[str, object]:
    with contextmanager(get_session)() as session:
        cluster = await list_apps(settings, clients, session, reads)
        rows = session.exec(
            select(Incident).order_by(
                (col(Incident.status) == IncidentStatus.awaiting_approval).desc(),
                col(Incident.updated_at).desc(),
            ).limit(50)
        ).all()
        return {
            "dryRun": settings.dry_run,
            "apps": [
                {"name": app.name, "namespace": app.namespace, "state": app.state,
                 "detail": redact_secrets(app.detail)[:200], "replicas": app.replicas,
                 "readyReplicas": app.ready_replicas}
                for app in cluster.apps[:300]
            ],
            "problems": [
                {"namespace": item.namespace, "message": redact_secrets(item.message)[:200]}
                for item in cluster.problems[:20]
            ],
            "incidents": [incident_summary(IncidentResponse.model_validate(row)) for row in rows],
        }


def incident_summary(incident: IncidentResponse) -> dict[str, object]:
    diagnosis = incident.diagnosis
    verification = incident.verification
    decided_via_telegram = (incident.decided_by or "").endswith(" (Telegram)")
    return {
        "id": incident.id,
        "name": incident.deployment_name or incident.pod_name,
        "namespace": incident.namespace,
        "status": incident.status,
        "createdAt": incident.created_at.isoformat(),
        "updatedAt": incident.updated_at.isoformat(),
        "decision": incident.decision,
        "decisionSource": "Telegram" if decided_via_telegram else None,
        "verified": verification is not None and verification.outcome == "healthy",
        "cause": redact_secrets(diagnosis.root_cause)[:300] if diagnosis else None,
        "action": incident.proposed_action,
        "report": redact_secrets(incident.report)[:750] if incident.report else None,
    }


async def run_hosted_sync(settings: Settings, clients: Clients, reads: ClusterReads) -> None:
    if not settings.hosted_sync_url:
        return
    headers = {"Authorization": f"Bearer {settings.hosted_sync_token.get_secret_value()}"}
    async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
        failed = False
        while True:
            try:
                payload = await snapshot(settings, clients, reads)
                response = await client.post(
                    settings.hosted_sync_url, json=payload, headers=headers,
                )
                response.raise_for_status()
                if failed:
                    logger.info("Hosted cluster sync recovered")
                failed = False
            except Exception:
                if not failed:
                    logger.warning("Hosted cluster sync failed. Argus will retry.")
                failed = True
            await asyncio.sleep(15 if not failed else 30)
