"""Tests for the install in a cluster (deploy/argus.yaml, deploy/kustomization.yaml)
and the local cluster's variant of it (cluster/argus/).

Covers:
- Argus starts in dry run against the real cluster: DRY_RUN "true" in the
  ConfigMap (steering tech.md: DRY_RUN defaults to true), and DEMO_MODE is not set.
- No Secret, and no value of one, is written in deploy/: the Deployment only
  refers to the Secret argus-secrets, and starts without it.
- The pod runs as uid 10001, never as root, with a read-only root filesystem, no
  privilege escalation and no capabilities; one replica that stops before the
  next starts (one writer for SQLite), with /data on its own volume.
- The install brings Argus's permissions and leaves the demo's chaos RBAC out.
- The local variant changes only what it says: the image, the namespace it
  watches, live fixes and the chaos buttons.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[2]
DEPLOY = REPO / "deploy"
LOCAL = REPO / "cluster" / "argus" / "kustomization.yaml"


def _documents(path: Path) -> list[dict[str, Any]]:
    return [doc for doc in yaml.safe_load_all(path.read_text(encoding="utf-8")) if doc]


def _one(kind: str) -> dict[str, Any]:
    (found,) = [doc for doc in _documents(DEPLOY / "argus.yaml") if doc["kind"] == kind]
    return found


def _container() -> dict[str, Any]:
    (container,) = _one("Deployment")["spec"]["template"]["spec"]["containers"]
    return dict(container)


class TestSettings:
    def test_it_starts_in_dry_run_against_the_real_cluster(self) -> None:
        settings = _one("ConfigMap")["data"]
        assert settings["DRY_RUN"] == "true"
        assert settings["KUBERNETES_MODE"] == "real"
        assert "DEMO_MODE" not in settings

    def test_every_value_is_a_string(self) -> None:
        # A ConfigMap holds strings; an unquoted true would be rejected.
        assert all(isinstance(value, str) for value in _one("ConfigMap")["data"].values())


class TestSecrets:
    def test_no_secret_is_written_in_the_install(self) -> None:
        for path in sorted(DEPLOY.glob("*.yaml")):
            kinds = {doc.get("kind") for doc in _documents(path)}
            assert "Secret" not in kinds, path.name

    def test_the_settings_hold_no_secret_by_name(self) -> None:
        names = set(_one("ConfigMap")["data"])
        for secret in ("ACCESS_CODE", "WEBHOOK_TOKEN", "OPENAI_API_KEY", "TELEGRAM_BOT_TOKEN"):
            assert secret not in names

    def test_the_pod_refers_to_the_secret_and_starts_without_it(self) -> None:
        sources = _container()["envFrom"]
        assert {"configMapRef": {"name": "argus-settings"}} in sources
        assert {"secretRef": {"name": "argus-secrets", "optional": True}} in sources


class TestPod:
    def test_it_never_runs_as_root(self) -> None:
        pod = _one("Deployment")["spec"]["template"]["spec"]
        assert pod["securityContext"]["runAsNonRoot"] is True
        assert pod["securityContext"]["runAsUser"] == 10001
        assert pod["securityContext"]["fsGroup"] == 10001
        assert pod["serviceAccountName"] == "argus-agent"

    def test_the_container_can_change_nothing_of_its_own(self) -> None:
        context = _container()["securityContext"]
        assert context["readOnlyRootFilesystem"] is True
        assert context["allowPrivilegeEscalation"] is False
        assert context["capabilities"] == {"drop": ["ALL"]}

    def test_one_writer_for_sqlite(self) -> None:
        spec = _one("Deployment")["spec"]
        assert spec["replicas"] == 1
        assert spec["strategy"] == {"type": "Recreate"}
        mounts = {mount["mountPath"]: mount["name"] for mount in _container()["volumeMounts"]}
        volumes = {volume["name"]: volume for volume in spec["template"]["spec"]["volumes"]}
        assert volumes[mounts["/data"]]["persistentVolumeClaim"]["claimName"] == "argus-data"

    def test_it_is_checked_on_its_health_address(self) -> None:
        container = _container()
        for probe in ("startupProbe", "readinessProbe", "livenessProbe"):
            assert container[probe]["httpGet"]["path"] == "/healthz", probe


class TestKustomizations:
    def test_the_install_brings_its_permissions_and_no_chaos(self) -> None:
        (kustomization,) = _documents(DEPLOY / "kustomization.yaml")
        assert kustomization["resources"] == ["argus-rbac.yaml", "argus.yaml"]

    def test_the_local_variant_changes_only_what_it_says(self) -> None:
        (local,) = _documents(LOCAL)
        assert local["resources"] == ["../../deploy", "../rbac"]
        (image,) = local["images"]
        assert (image["newName"], image["newTag"]) == ("argus-agent", "local")
        (patch,) = local["patches"]
        changed = {op["path"]: op["value"] for op in yaml.safe_load(patch["patch"])}
        assert changed == {
            "/data/WATCHED_NAMESPACES": "crypt",
            "/data/DRY_RUN": "false",
            "/data/DEMO_MODE": "true",
        }
