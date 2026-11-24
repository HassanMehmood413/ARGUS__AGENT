"""Tests for Argus's permissions in a cluster (Phase 4, P4-T07).

The manifests are parsed, not applied (``make rbac-check`` applies them to the
kind cluster and asks it).

Covers:
- deploy/argus-rbac.yaml: the namespace, the service account and a
  ClusterRole with exactly the permissions Argus needs; no ClusterRoleBinding,
  no wildcard, no Secrets, and patch on Deployments as the only write.
- Every call the real Kubernetes client makes is covered by the ClusterRole, and
  a new call fails this test until its permission is decided.
- cluster/rbac/rolebinding-crypt.yaml binds the ClusterRole to the service
  account in namespace crypt only.
- The expectations of scripts/rbac_check.py agree with the manifest.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
RBAC = REPO / "deploy" / "argus-rbac.yaml"
BINDING = REPO / "cluster" / "rbac" / "rolebinding-crypt.yaml"
REAL_CLIENT = REPO / "backend" / "app" / "integrations" / "kubernetes_real.py"
CHECKER = REPO / "backend" / "scripts" / "rbac_check.py"

Grant = tuple[str, str, str]
"""(API group, resource, verb)."""

NEEDED: frozenset[Grant] = frozenset(
    {
        ("", "pods", "get"),
        ("", "pods", "list"),
        ("", "pods", "watch"),
        ("", "pods/log", "get"),
        ("", "pods/log", "list"),
        ("", "pods/log", "watch"),
        ("", "events", "get"),
        ("", "events", "list"),
        ("", "events", "watch"),
        ("apps", "replicasets", "get"),
        ("apps", "replicasets", "list"),
        ("apps", "replicasets", "watch"),
        ("apps", "deployments", "get"),
        ("apps", "deployments", "list"),
        ("apps", "deployments", "watch"),
        ("apps", "deployments", "patch"),
    }
)
"""Exactly what the ClusterRole grants."""

API_CALLS: dict[str, Grant] = {
    "list_namespaced_pod": ("", "pods", "list"),
    "read_namespaced_pod_log": ("", "pods/log", "get"),
    "list_namespaced_event": ("", "events", "list"),
    "read_namespaced_deployment": ("apps", "deployments", "get"),
    "list_namespaced_deployment": ("apps", "deployments", "list"),
    "list_namespaced_replica_set": ("apps", "replicasets", "list"),
    "patch_namespaced_deployment": ("apps", "deployments", "patch"),
}
"""The permission each call of the real client needs."""


def _documents(path: Path) -> list[dict[str, Any]]:
    return [doc for doc in yaml.safe_load_all(path.read_text(encoding="utf-8")) if doc]


def _one(documents: list[dict[str, Any]], kind: str) -> dict[str, Any]:
    (found,) = [doc for doc in documents if doc["kind"] == kind]
    return found


def _grants(role: dict[str, Any]) -> set[Grant]:
    return {
        (group, resource, verb)
        for rule in role["rules"]
        for group in rule["apiGroups"]
        for resource in rule["resources"]
        for verb in rule["verbs"]
    }


@pytest.fixture(scope="module")
def manifest() -> list[dict[str, Any]]:
    return _documents(RBAC)


@pytest.fixture(scope="module")
def grants(manifest: list[dict[str, Any]]) -> set[Grant]:
    return _grants(_one(manifest, "ClusterRole"))


# ── The manifest ──────────────────────────────────────────────────────────────


class TestManifest:
    def test_what_it_contains(self, manifest: list[dict[str, Any]]) -> None:
        assert [(doc["kind"], doc["metadata"]["name"]) for doc in manifest] == [
            ("Namespace", "argus"),
            ("ServiceAccount", "argus-agent"),
            ("ClusterRole", "argus-agent"),
        ]
        assert _one(manifest, "ServiceAccount")["metadata"]["namespace"] == "argus"

    def test_it_binds_nothing_by_itself(self, manifest: list[dict[str, Any]]) -> None:
        kinds = {doc["kind"] for doc in manifest}
        assert not kinds & {"ClusterRoleBinding", "RoleBinding"}

    def test_exactly_what_argus_needs(self, grants: set[Grant]) -> None:
        # pods/log and events are read with get/list/watch like the rest of
        # the evidence; patch on Deployments is the only write.
        assert grants == NEEDED

    def test_no_wildcard_no_secrets_and_one_kind_of_write(
        self, manifest: list[dict[str, Any]], grants: set[Grant]
    ) -> None:
        text = RBAC.read_text(encoding="utf-8")
        assert "*" not in re.sub(r"#.*", "", text)
        assert not {resource for _, resource, _ in grants} & {"secrets", "configmaps"}
        writes = {(g, r, v) for g, r, v in grants if v not in {"get", "list", "watch"}}
        assert writes == {("apps", "deployments", "patch")}

    def test_every_call_of_the_real_client_is_allowed(self, grants: set[Grant]) -> None:
        source = REAL_CLIENT.read_text(encoding="utf-8")
        calls = set(re.findall(r"self\._(?:core|apps)\.(\w+)", source))
        unknown = calls - set(API_CALLS)
        assert not unknown, f"decide the permission of {sorted(unknown)} in API_CALLS"
        for call in calls:
            assert API_CALLS[call] in grants, call


# ── The binding for the local cluster ─────────────────────────────────────────


class TestBinding:
    def test_the_role_for_the_account_in_crypt_only(self) -> None:
        (binding,) = _documents(BINDING)
        assert binding["kind"] == "RoleBinding"
        assert binding["metadata"] == {
            "name": "argus-agent",
            "namespace": "crypt",
            "labels": {"app.kubernetes.io/name": "argus-agent"},
        }
        assert binding["roleRef"] == {
            "apiGroup": "rbac.authorization.k8s.io",
            "kind": "ClusterRole",
            "name": "argus-agent",
        }
        assert binding["subjects"] == [
            {"kind": "ServiceAccount", "name": "argus-agent", "namespace": "argus"}
        ]

    def test_the_cluster_folder_holds_no_cluster_wide_binding(self) -> None:
        folder = BINDING.parent
        for path in sorted(folder.glob("*.yaml")):
            if path.name == "kustomization.yaml":
                continue  # a list of files for `kubectl apply -k`, not an object
            assert {doc["kind"] for doc in _documents(path)} <= {"RoleBinding"}, path.name

    def test_the_folders_kustomization_lists_only_its_own_bindings(self) -> None:
        (kustomization,) = _documents(BINDING.parent / "kustomization.yaml")
        resources = kustomization["resources"]
        assert resources
        for name in resources:
            assert "/" not in name, name
            assert (BINDING.parent / name).is_file(), name


# ── The checker of make rbac-check ────────────────────────────────────────────


def _checker() -> ModuleType:
    """scripts/rbac_check.py, loaded once.  It is registered under its name
    first: its dataclasses resolve their annotations through sys.modules."""
    if "rbac_check" in sys.modules:
        return sys.modules["rbac_check"]
    spec = importlib.util.spec_from_file_location("rbac_check", CHECKER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["rbac_check"] = module
    spec.loader.exec_module(module)
    return module


def _as_grant(verb: str, resource: str) -> Grant:
    name, _, group = resource.partition(".")
    return (group, name, verb)


class TestChecker:
    def test_its_expectations_agree_with_the_manifest(self, grants: set[Grant]) -> None:
        checker = _checker()
        for expectation in checker.EXPECTED:
            granted = _as_grant(expectation.verb, expectation.resource) in grants
            bound = expectation.namespace == "crypt"
            assert expectation.allowed == (granted and bound), expectation

    def test_it_checks_every_permission_argus_needs(self, grants: set[Grant]) -> None:
        checker = _checker()
        asked = {_as_grant(e.verb, e.resource) for e in checker.EXPECTED if e.allowed}
        uses = set(API_CALLS.values())
        assert uses <= asked

    def test_it_checks_the_writes_argus_must_never_make(self) -> None:
        checker = _checker()
        refused = {(e.verb, e.resource) for e in checker.EXPECTED if not e.allowed}
        assert {
            ("delete", "deployments.apps"),
            ("get", "secrets"),
            ("create", "pods/exec"),
        } <= refused
        assert any(e.namespace is None for e in checker.EXPECTED)
        assert any(e.namespace not in {"crypt", None} for e in checker.EXPECTED)
