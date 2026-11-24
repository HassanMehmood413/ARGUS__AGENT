"""The Secrets Argus needs inside the local kind cluster (``make cluster-install``).

1. Namespace ``argus``, if it is missing.
2. Secret ``argus-secrets`` in ``argus``, if it is missing: ACCESS_CODE (it
   unlocks fixes and approvals on the dashboard) and WEBHOOK_TOKEN (Alertmanager
   must send it), both new random values. An existing Secret is left as it is,
   with any keys you added (OPENAI_API_KEY, TELEGRAM_BOT_TOKEN, ...).
3. Secret ``argus-webhook`` in ``monitoring`` with the same WEBHOOK_TOKEN under the
   key ``token``: Alertmanager mounts it (alertmanager-in-cluster-values.yaml).

No value is printed, written to a file or put on a command line: each Secret goes
to ``kubectl create`` or ``kubectl replace`` on standard input. (``kubectl apply``
is not used: it would copy the values, readable, into an annotation.)

Read the access code afterwards::

    kubectl --context kind-argus -n argus get secret argus-secrets \\
      -o jsonpath="{.data.ACCESS_CODE}" | base64 -d

Usage::

    uv run python scripts/cluster_secrets.py --context kind-argus
"""

from __future__ import annotations

import argparse
import base64
import json
import secrets
import subprocess
import sys
from typing import Any

LABELS = {"app.kubernetes.io/name": "argus-agent"}


class Kubectl:
    def __init__(self, context: str) -> None:
        self.context = context

    def run(self, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["kubectl", "--context", self.context, *args],
            input=stdin,
            capture_output=True,
            text=True,
            check=False,
        )

    def exists(self, *args: str) -> bool:
        return self.run("get", *args, "-o", "name").returncode == 0

    def must(self, what: str, *args: str, stdin: str | None = None) -> str:
        """Run kubectl; stop with a short reason if it fails. Its error text is
        shown only for commands that carry no secret."""
        result = self.run(*args, stdin=stdin)
        if result.returncode != 0:
            detail = "" if stdin is not None else f": {result.stderr.strip()}"
            sys.exit(f"Could not {what} (kubectl exit {result.returncode}){detail}")
        return result.stdout


def secret(name: str, namespace: str, values: dict[str, str]) -> str:
    manifest: dict[str, Any] = {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": name, "namespace": namespace, "labels": LABELS},
        "type": "Opaque",
        "stringData": values,
    }
    return json.dumps(manifest)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--context", default="kind-argus", help="the kind cluster's context")
    context = parser.parse_args().context
    kubectl = Kubectl(context)

    if not kubectl.exists("namespace", "argus"):
        # --save-config: `kubectl apply -k` takes it over later without a warning.
        kubectl.must("create namespace argus", "create", "namespace", "argus", "--save-config")
        print("namespace argus: created")

    if kubectl.exists("-n", "argus", "secret", "argus-secrets"):
        print("secret argus/argus-secrets: exists, left as it is")
    else:
        values = {
            "ACCESS_CODE": secrets.token_urlsafe(24),
            "WEBHOOK_TOKEN": secrets.token_urlsafe(32),
        }
        kubectl.must(
            "create argus/argus-secrets",
            "create",
            "-f",
            "-",
            stdin=secret("argus-secrets", "argus", values),
        )
        print("secret argus/argus-secrets: created (ACCESS_CODE, WEBHOOK_TOKEN)")

    data = json.loads(
        kubectl.must(
            "read argus/argus-secrets",
            "-n",
            "argus",
            "get",
            "secret",
            "argus-secrets",
            "-o",
            "json",
        )
    )
    encoded = (data.get("data") or {}).get("WEBHOOK_TOKEN")
    if not encoded:
        sys.exit("argus/argus-secrets has no WEBHOOK_TOKEN: add one, then run this again.")
    token = base64.b64decode(encoded).decode()

    if not kubectl.exists("namespace", "monitoring"):
        sys.exit("Namespace monitoring is missing: run `make monitoring-up` first.")
    webhook = secret("argus-webhook", "monitoring", {"token": token})
    if kubectl.exists("-n", "monitoring", "secret", "argus-webhook"):
        kubectl.must("replace monitoring/argus-webhook", "replace", "-f", "-", stdin=webhook)
        print("secret monitoring/argus-webhook: replaced with the current WEBHOOK_TOKEN")
    else:
        kubectl.must("create monitoring/argus-webhook", "create", "-f", "-", stdin=webhook)
        print("secret monitoring/argus-webhook: created with the current WEBHOOK_TOKEN")


if __name__ == "__main__":
    main()
