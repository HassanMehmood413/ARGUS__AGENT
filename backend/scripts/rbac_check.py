"""Check what Argus's service account may do on the kind cluster (``make rbac-check``).

``make rbac-check`` applies ``deploy/argus-rbac.yaml`` and
``cluster/rbac/rolebinding-crypt.yaml`` first.  This script then asks the
cluster, as Argus's service account, about every permission Argus needs and
every one it must not have::

    kubectl auth can-i <verb> <resource> --namespace <ns> \\
        --as=system:serviceaccount:argus:argus-agent

and fails when any answer differs from ``EXPECTED``.  It changes nothing in
the cluster.

Usage::

    uv run python scripts/rbac_check.py --context kind-argus
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from dataclasses import dataclass

SERVICE_ACCOUNT = "system:serviceaccount:argus:argus-agent"


@dataclass(frozen=True)
class Expectation:
    verb: str
    resource: str
    namespace: str | None
    """None for a cluster-wide question."""

    allowed: bool


def _allow(verb: str, resource: str, namespace: str = "crypt") -> Expectation:
    return Expectation(verb, resource, namespace, allowed=True)


def _deny(verb: str, resource: str, namespace: str | None = "crypt") -> Expectation:
    return Expectation(verb, resource, namespace, allowed=False)


EXPECTED: tuple[Expectation, ...] = (
    # What Argus needs, in the namespace it watches.
    _allow("get", "pods"),
    _allow("list", "pods"),
    _allow("watch", "pods"),
    _allow("get", "pods/log"),
    _allow("list", "events"),
    _allow("get", "replicasets.apps"),
    _allow("list", "replicasets.apps"),
    _allow("get", "deployments.apps"),
    _allow("list", "deployments.apps"),
    _allow("patch", "deployments.apps"),
    # Nothing else there: no deletes, no creates, no Secrets, no exec.
    _deny("delete", "deployments.apps"),
    _deny("create", "deployments.apps"),
    _deny("update", "deployments.apps"),
    _deny("delete", "pods"),
    _deny("create", "pods"),
    _deny("create", "pods/exec"),
    _deny("patch", "replicasets.apps"),
    _deny("delete", "replicasets.apps"),
    _deny("get", "secrets"),
    _deny("list", "secrets"),
    _deny("list", "configmaps"),
    _deny("patch", "statefulsets.apps"),
    # Nothing in the namespaces it does not watch.
    _deny("list", "pods", "default"),
    _deny("patch", "deployments.apps", "default"),
    _deny("get", "pods", "kube-system"),
    _deny("patch", "deployments.apps", "monitoring"),
    # Nothing cluster-wide.
    _deny("list", "nodes", None),
    _deny("list", "namespaces", None),
    _deny("create", "clusterrolebindings.rbac.authorization.k8s.io", None),
)


def ask(kubectl: str, context: str, expectation: Expectation) -> bool:
    """The cluster's answer: may the service account do it?"""
    command = [
        kubectl,
        "--context",
        context,
        "auth",
        "can-i",
        expectation.verb,
        expectation.resource,
        f"--as={SERVICE_ACCOUNT}",
    ]
    if expectation.namespace is not None:
        command += ["--namespace", expectation.namespace]
    result = subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)
    answer = result.stdout.strip().splitlines()[0] if result.stdout.strip() else ""
    if answer not in {"yes", "no"}:
        raise RuntimeError(
            f"kubectl auth can-i gave no answer (exit {result.returncode}): "
            f"{result.stderr.strip() or result.stdout.strip()}"
        )
    return answer == "yes"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--context", required=True, help="kubeconfig context, e.g. kind-argus")
    args = parser.parse_args()
    kubectl = shutil.which("kubectl")
    if kubectl is None:
        print("kubectl is not installed or not on PATH.", file=sys.stderr)
        return 2

    failures = 0
    for expectation in EXPECTED:
        where = expectation.namespace or "(cluster)"
        question = f"{expectation.verb} {expectation.resource} in {where}"
        allowed = ask(kubectl, args.context, expectation)
        ok = allowed == expectation.allowed
        failures += not ok
        verdict = "allowed" if allowed else "refused"
        expected = "allowed" if expectation.allowed else "refused"
        mark = "ok  " if ok else "FAIL"
        print(f"{mark} {question}: {verdict}" + ("" if ok else f" (expected {expected})"))

    total = len(EXPECTED)
    if failures:
        print(f"\n{failures} of {total} checks failed.", file=sys.stderr)
        return 1
    print(f"\nAll {total} checks passed: Argus can do what it needs, and nothing else.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
