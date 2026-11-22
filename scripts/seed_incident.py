"""Send one fake Alertmanager alert to a running Argus backend.

For manual testing and demos when no Alertmanager is wired up. It posts the
same payload shape Alertmanager sends (webhook version 4), so the backend
treats it exactly like a real alert.

Uses only the Python standard library:

    python scripts/seed_incident.py                          # crash-wraith in crypt
    python scripts/seed_incident.py --deployment memory-zombie --severity warning
    python scripts/seed_incident.py --url http://localhost:8000 --namespace default

The namespace must be in the backend's WATCHED_NAMESPACES, otherwise the alert
is skipped (the response says so).
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from datetime import UTC, datetime

ALERT_NAMES = {
    "memory-zombie": "KubeContainerOOMKilled",
    "crash-wraith": "KubePodCrashLooping",
    "cursed-release": "KubePodImagePullBackOff",
}


def build_payload(deployment: str, namespace: str, severity: str, alertname: str) -> dict:
    labels = {
        "alertname": alertname,
        "namespace": namespace,
        "deployment": deployment,
        "severity": severity,
    }
    return {
        "version": "4",
        "groupKey": f'{{}}:{{alertname="{alertname}"}}',
        "truncatedAlerts": 0,
        "status": "firing",
        "receiver": "argus",
        "groupLabels": {"alertname": alertname},
        "commonLabels": labels,
        "commonAnnotations": {},
        "externalURL": "http://seed-incident.local",
        "alerts": [
            {
                "status": "firing",
                "labels": labels,
                "annotations": {"summary": f"{deployment} is unhealthy (seeded by hand)"},
                "startsAt": datetime.now(UTC).isoformat(),
                "endsAt": "0001-01-01T00:00:00Z",
                "generatorURL": "http://seed-incident.local",
            }
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default="http://localhost:8000", help="backend base URL")
    parser.add_argument("--deployment", default="crash-wraith", help="target Deployment")
    parser.add_argument("--namespace", default="crypt", help="namespace of the Deployment")
    parser.add_argument("--severity", default="critical", help="alert severity label")
    parser.add_argument("--alertname", default=None, help="alert name (chosen by default)")
    args = parser.parse_args()

    alertname = args.alertname or ALERT_NAMES.get(args.deployment, "ArgusSeededAlert")
    payload = build_payload(args.deployment, args.namespace, args.severity, alertname)
    endpoint = f"{args.url.rstrip('/')}/api/v1/webhooks/alertmanager"
    request = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        print(f"The backend answered {exc.code}: {exc.read().decode('utf-8', 'replace')}")
        return 1
    except urllib.error.URLError as exc:
        print(f"Could not reach {endpoint}: {exc.reason}. Is the backend running?")
        return 1

    created = body.get("created", [])
    if created:
        print(f"Created incident {created[0]} for {args.namespace}/{args.deployment}.")
        print(f"See it at {args.url.rstrip('/')}/api/v1/incidents/{created[0]}")
        return 0
    if body.get("duplicates"):
        print("No new incident: this alert already has an open incident.")
        return 0
    print(
        f"No incident was created (skipped: {body.get('skipped', 0)}). "
        f"Is '{args.namespace}' in the backend's WATCHED_NAMESPACES?"
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
