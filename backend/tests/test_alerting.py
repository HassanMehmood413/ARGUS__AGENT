"""Tests for the alerting Argus offers to copy: the Prometheus alert rules for the
namespaces it watches (app.alerting) and the Alertmanager configuration that sends
their alerts to it (app.api.status.alertmanager_snippet), on the Summoning Circle.

Covers:
- The rules for any watched namespaces: every selector names exactly them, every
  alert's name starts with Argus, and the file is a PrometheusRule that a default
  kube-prometheus-stack picks up (its release label).
- The demo cluster's rules are the same rules for namespace crypt: one source.
- The Alertmanager configuration sends Argus exactly its own alerts of the watched
  namespaces, as a copy (continue), and holds back the general alerts of a
  container a specific one already describes; its inhibit rules name real alerts.
- Namespace names are checked at startup: any other text would break both files.
- GET /api/v1/health/components carries both.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.alerting import NAMESPACES_PLACEHOLDER, alert_rules
from app.api.status import alertmanager_snippet
from app.config import Settings

REPO = Path(__file__).resolve().parents[2]
DEMO_RULES = REPO / "cluster" / "monitoring" / "argus-alert-rules.yaml"

SHOP = Settings(watched_namespaces=["shop", "cart"])


def _rules(settings: Settings) -> list[dict[str, Any]]:
    document = yaml.safe_load(alert_rules(settings))
    (group,) = document["spec"]["groups"]
    rules: list[dict[str, Any]] = group["rules"]
    return rules


def _alert_names() -> set[str]:
    return {rule["alert"] for rule in _rules(SHOP)}


class TestRules:
    def test_every_selector_names_the_watched_namespaces(self) -> None:
        text = alert_rules(SHOP)
        assert NAMESPACES_PLACEHOLDER not in text
        assert "crypt" not in text
        for rule in _rules(SHOP):
            selectors = re.findall(r'namespace=~?"([^"]*)"', rule["expr"])
            assert selectors, rule["alert"]
            assert set(selectors) == {"shop|cart"}, rule["alert"]

    def test_each_alert_is_argus_own_and_says_how_bad_it_is(self) -> None:
        for rule in _rules(SHOP):
            assert rule["alert"].startswith("Argus"), rule["alert"]
            assert rule["labels"]["severity"] in {"critical", "warning"}
            assert rule["annotations"]["summary"]

    def test_it_is_a_rule_file_a_default_monitoring_stack_picks_up(self) -> None:
        document = yaml.safe_load(alert_rules(SHOP))
        assert document["apiVersion"] == "monitoring.coreos.com/v1"
        assert document["kind"] == "PrometheusRule"
        assert document["metadata"]["labels"]["release"] == "kube-prometheus-stack"

    def test_the_demo_rules_are_the_same_rules_for_crypt(self) -> None:
        demo = yaml.safe_load(DEMO_RULES.read_text(encoding="utf-8"))
        (demo_group,) = demo["spec"]["groups"]
        assert demo_group["rules"] == _rules(Settings(watched_namespaces=["crypt"]))

    def test_without_a_namespace_the_place_to_fill_in_is_plain(self) -> None:
        assert 'namespace=~"<namespace>"' in alert_rules(Settings(watched_namespaces=[]))


class TestAlertmanager:
    def _config(self, settings: Settings = SHOP) -> dict[str, Any]:
        config: dict[str, Any] = yaml.safe_load(alertmanager_snippet(settings))
        return config

    def test_argus_gets_a_copy_of_exactly_its_own_alerts(self) -> None:
        (route,) = self._config()["route"]["routes"]
        assert route["receiver"] == "argus"
        assert route["continue"] is True
        assert route["matchers"] == ['namespace =~ "shop|cart"', 'alertname =~ "Argus.+"']

    def test_one_broken_container_opens_one_incident(self) -> None:
        inhibit = self._config()["inhibit_rules"]
        assert len(inhibit) == 2
        for rule in inhibit:
            assert rule["equal"] == ["namespace", "pod", "container"]

    def test_the_inhibit_rules_name_alerts_that_exist(self) -> None:
        text = yaml.safe_dump(self._config()["inhibit_rules"])
        named = set(re.findall(r"Argus[A-Za-z]+", text))
        assert named
        assert named <= _alert_names()

    def test_it_parses_with_and_without_a_token(self) -> None:
        with_token = Settings(watched_namespaces=["shop"], webhook_token="x" * 40)
        config = self._config(with_token)
        (receiver,) = config["receivers"]
        (webhook,) = receiver["webhook_configs"]
        assert webhook["http_config"]["authorization"]["credentials"] == "<WEBHOOK_TOKEN>"
        assert "http_config" not in self._config()["receivers"][0]["webhook_configs"][0]


class TestNamespaceNames:
    @pytest.mark.parametrize("name", ["Shop", 'a"b', "x.y", "-a", "a-", "a" * 64, "shop|cart"])
    def test_a_name_kubernetes_would_refuse_stops_argus(self, name: str) -> None:
        with pytest.raises(ValidationError):
            Settings(watched_namespaces=[name])

    def test_names_are_trimmed_and_kept_once(self) -> None:
        settings = Settings(watched_namespaces=" shop, cart ,shop")
        assert settings.watched_namespaces == ["shop", "cart"]


def test_the_summoning_circle_offers_the_rules_and_the_configuration(client: TestClient) -> None:
    body = client.get("/api/v1/health/components").json()
    assert "kind: PrometheusRule" in body["alertRules"]
    assert 'namespace=~"default"' in body["alertRules"]
    assert 'alertname =~ "Argus.+"' in body["alertmanagerSnippet"]
