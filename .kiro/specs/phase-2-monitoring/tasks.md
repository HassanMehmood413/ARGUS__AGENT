# Implementation Plan: Phase 2 — Real Monitoring

## Overview

A task is done only when `make backend-check` passes (ruff, mypy strict, full pytest
suite) for backend tasks, or `make frontend-check` passes for frontend tasks.

Owner assignments follow `.kiro/steering/roadmap.md`. Claude owns P2-T01 through
P2-T04, the backend half of P2-T06, and P2-T07. Kiro owns P2-T05 and the manifest
half of P2-T06.

## Task Dependency Graph

```json
{
  "waves": [
    {
      "id": 1,
      "tasks": ["1", "2", "5"],
      "note": "P2-T01 and P2-T02 are independent backend; P2-T05 is Kiro cluster work"
    },
    {
      "id": 2,
      "tasks": ["3"],
      "note": "Requires PodInfo.waiting_reason from task 1 and PrometheusMetrics from task 2"
    },
    {
      "id": 3,
      "tasks": ["4", "6"],
      "note": "P2-T04 wires real clients into collect_evidence; P2-T06 wires Alertmanager"
    },
    {
      "id": 4,
      "tasks": ["7"],
      "note": "Integration verification; depends on all earlier tasks"
    }
  ]
}
```

## Tasks

- [ ] 1. **P2-T01 — KubernetesClient interface and real implementation** *(owner: Claude)*

  Rename the existing `KubernetesClient` class to `FakeKubernetesClient` and introduce
  `KubernetesClientBase` as an abstract base class with the same public method
  signatures. Update all existing callers to reference `KubernetesClientBase`.

  Add `PodInfo.waiting_reason: str | None` and set it to `"CrashLoopBackOff"` for the
  `crash-wraith` victim in `FakeKubernetesClient`.

  Implement `RealKubernetesClient(KubernetesClientBase)`:
  - Loads credentials from the in-cluster service account first, then kubeconfig;
    raises `KubernetesConfigError` if neither works.
  - Wraps every `kubernetes` Python client call with `asyncio.to_thread` and
    `asyncio.wait_for(timeout=settings.kubernetes_timeout_seconds)`.
  - `list_pods`: reads `CoreV1Api.list_namespaced_pod`; maps `V1Pod` to `PodInfo`
    including `waiting_reason` from `container_statuses[0].state.waiting.reason`
    and `last_termination_reason` from
    `container_statuses[0].last_state.terminated.reason`.
  - `get_pod_logs`: reads `CoreV1Api.read_namespaced_pod_log(tail_lines=200)`.
  - `get_pod_logs_previous`: same call with `previous=True`; raises
    `PreviousLogsUnavailableError` on `ApiException`.
  - `get_events`: reads `CoreV1Api.list_namespaced_event` with an optional
    `field_selector` or pod-name filter.
  - `get_deployment`: reads `AppsV1Api.read_namespaced_deployment`; returns
    `DeploymentInfo`.
  - `get_replicasets`: reads `AppsV1Api.list_namespaced_replica_set` filtered by
    deployment label; returns `list[ReplicaSetInfo]` with `revision` from the
    `deployment.kubernetes.io/revision` annotation.
  - Write methods keep the existing `_refuse_write` behavior unchanged.

  Add `resolve_deployment(pod_name, namespace, client)` async function that walks
  `ownerReferences` from pod to ReplicaSet to Deployment, falling back to the existing
  label-based `deployment_name_for` helper.

  Add `get_kubernetes_client(settings) -> KubernetesClientBase` factory to
  `app/integrations/clients.py`.

  Add to `app/config.py`: `KUBERNETES_MODE` (default `"fake"`, validated to
  `{"fake", "real"}`), `KUBERNETES_TIMEOUT_SECONDS` (default 10, ge=1, le=120). Add
  both to `backend/.env.example`.

  Add exception types: `KubernetesTimeoutError`, `KubernetesConfigError`,
  `PreviousLogsUnavailableError`.

  Tests (`tests/test_kubernetes_client.py`, `tests/test_deployment_resolver.py`):
  - FakeKubernetesClient: existing tests pass with the new class name.
  - FakeKubernetesClient: `crash-wraith` pod has `waiting_reason="CrashLoopBackOff"`.
  - RealKubernetesClient: inject mock `CoreV1Api` and `AppsV1Api`; assert correct
    `PodInfo` mapping for a pod in `Running` phase with `CrashLoopBackOff` waiting
    reason.
  - RealKubernetesClient: timeout triggers `KubernetesTimeoutError`.
  - RealKubernetesClient: `get_pod_logs_previous` raises `PreviousLogsUnavailableError`
    when the mock returns `ApiException`.
  - Namespace guard: for any namespace not in `watched_namespaces`, every read method
    on both implementations raises `NamespaceNotWatchedError`.
  - Deployment resolver: pod with `ownerReferences` → correct Deployment name.
  - Deployment resolver: missing `ownerReferences` → label-based fallback.

  *Covers: R1, R2, R3, R9.1, R9.2*

- [ ] 2. **P2-T02 — Prometheus client** *(owner: Claude)*

  Create `app/integrations/prometheus.py` with `PrometheusClient`:
  - Constructor takes `settings: Settings`; reads `settings.prometheus_url` and
    `settings.prometheus_timeout_seconds`.
  - `async def get_metrics(deployment_name: str, namespace: str) -> PrometheusMetrics`
    issues the four PromQL instant queries from the design via `httpx.AsyncClient`.
    All four queries run concurrently with `asyncio.gather`.
  - Per-query timeout is `settings.prometheus_timeout_seconds`.
  - If Prometheus is unreachable or returns a non-2xx response, returns
    `PrometheusMetrics()` (all fields `None`) and collects one warning string.
  - If a single query returns an empty result, that metric stays `None` and a
    per-metric warning is collected; other metrics proceed normally.

  Add `PrometheusMetrics` Pydantic model to `app/agents/evidence.py`.

  Add `get_prometheus_client(settings) -> PrometheusClient` factory to
  `app/integrations/clients.py`.

  Add `PROMETHEUS_TIMEOUT_SECONDS` (default 10, ge=1, le=120) to `app/config.py`
  and `backend/.env.example`.

  Tests (`tests/test_prometheus_client.py`):
  - Successful four-metric response (use `httpx.MockTransport`): all fields populated.
  - Prometheus unreachable: all fields `None`, one warning returned.
  - Single query empty: that field `None`, warning for that metric, others populated.
  - Timeout: all fields `None`, one warning.
  - No test makes a real HTTP call.

  *Covers: R4, R9.3*

- [ ] 3. **P2-T03 — Evidence builder: redaction, truncation, metrics** *(owner: Claude)*

  Create `app/integrations/redaction.py` with `redact_secrets(text: str) -> str`.
  Apply six patterns using compiled regex substitutions: bearer/token Authorization
  headers, `password=` / `password:` fields, `token=` / `token:` fields,
  `api_key=` / `apikey=` fields, OpenAI key pattern (`sk-[A-Za-z0-9_-]{32,}`).
  Every match is replaced with `[REDACTED]`.

  Update `app/agents/evidence.py`:
  - Raise `MAX_LOG_LINES` from 50 to 200.
  - Apply `redact_secrets` to `logs` before `_tail`.
  - Add `metrics: PrometheusMetrics | None = None` to the `Evidence` model.
  - Add `metrics` and `extra_warnings: Sequence[str] = ()` parameters to
    `build_evidence`; merge `extra_warnings` into `evidence.warnings`.
  - Add `waiting_reason: str | None = None` to `PodEvidence` and populate it from
    `PodInfo.waiting_reason`.

  Update `app/agents/patterns.py`: `_crash_loop_signals` checks
  `pod.waiting_reason == "CrashLoopBackOff"` in addition to
  `pod.phase == "CrashLoopBackOff"`.

  Tests (`tests/test_evidence_builder.py`, `tests/test_redaction_property.py`):
  - Truncation: a 300-line log produces `Evidence.logs` with exactly 200 lines.
  - Redaction applied before truncation: a secret in line 1 of a 300-line log is gone.
  - Metrics passed through to `Evidence.metrics`.
  - `extra_warnings` appended to `Evidence.warnings`.
  - `waiting_reason` from `PodInfo` appears in `PodEvidence.waiting_reason`.
  - Pattern detector recognises `CrashLoopBackOff` via `waiting_reason` when
    `pod.phase == "Running"`.
  - Property test (`@given(log_with_secret)`): for each of the six secret patterns,
    `redact_secrets` output does not contain the original secret value.

  *Covers: R5, R9*

- [ ] 4. **P2-T04 — collect_evidence node: wiring real clients and webhook token** *(owner: Claude)*

  Update `app/agents/nodes/collect_evidence.py`:
  - Import `get_kubernetes_client` and `get_prometheus_client` from
    `app/integrations/clients.py`.
  - When `settings.kubernetes_mode == "real"`: call `resolve_deployment`; call
    `client.get_pod_logs_previous` first and fall back to `client.get_pod_logs` on
    `PreviousLogsUnavailableError` recording a warning; call
    `prometheus_client.get_metrics` and collect warnings.
  - When `settings.kubernetes_mode == "fake"`: behavior is identical to Phase 1.
  - Pass all collected warnings and metrics to `build_evidence`.
  - Persist the assembled `Evidence` to the incident row via `asyncio.to_thread`
    before returning.

  Update `app/api/webhooks.py`: when `settings.webhook_token` is non-empty, require a
  matching bearer token in the `Authorization` header; return HTTP 401 otherwise.
  The token is never logged.

  Add `WEBHOOK_TOKEN` as `SecretStr` (default `SecretStr("")`) to `app/config.py`
  and `backend/.env.example`.

  Tests (`tests/test_collect_evidence_node.py`, `tests/test_webhook_token.py`):
  - Fake mode: existing test passes unchanged.
  - Real mode with stub clients: `Evidence.metrics` populated; previous-log fallback
    warning present; Prometheus warning present when mock returns all-`None` metrics.
  - Webhook token set: missing header → 401; wrong token → 401; correct token → 200.
  - Webhook token not set: no `Authorization` header → 200.
  - Database write uses `asyncio.to_thread` (verify by patching).

  *Covers: R7.3, R7.4, R7.5, R8, R9.4*

- [ ] 5. **P2-T05 — PrometheusRule alert rules** *(owner: Kiro)*

  Create `cluster/monitoring/argus-alert-rules.yaml`: a `PrometheusRule` CRD object in
  namespace `monitoring` with rule group `argus-crypt-victims`. Define four alert rules
  from the design (CrashLoopBackOff, OOMKilled, ImagePullFailed, MemoryNear90Pct).
  Each alert carries labels `namespace: crypt` and `severity`.

  Verify on the kind cluster (`make monitoring-up && make victims-up`) that each alert
  appears in the Prometheus Alerts UI within 5 minutes of the matching victim breaking.

  *Covers: R6*

- [ ] 6. **P2-T06 — Alertmanager routing to Argus webhook** *(owner: Kiro manifests, Claude backend)*

  Kiro (manifests):
  - Create `cluster/monitoring/alertmanager-config-patch.yaml` with the
    `argus-webhook` receiver and a route matching `namespace=crypt`. Webhook URL:
    `http://host.docker.internal:8000/api/v1/webhooks/alertmanager`. Document the
    Linux alternative (`http://172.17.0.1:8000`) in a comment.
  - Apply the patch as a `kube-prometheus-stack` Helm values override; update
    `make monitoring-up` to include the patch automatically.

  Claude backend (delivered in P2-T04): bearer-token authentication on the webhook.

  Verify end-to-end: after `make victims-up`, an alert fired by a victim reaches the
  Argus webhook and creates an incident in the database.

  *Covers: R7*

- [ ] 7. **P2-T07 — Integration tests with real-client stubs** *(owner: Claude)*

  Write `tests/test_phase2_integration.py`: run the full agent graph with stub
  `RealKubernetesClient` and `PrometheusClient` instances (no real cluster, no real
  network). Assert:
  - `Evidence.metrics` is populated when the stub PrometheusClient returns data.
  - `Evidence.warnings` is empty when all stubs succeed.
  - When the stub PrometheusClient returns all-`None` metrics, `Evidence.warnings`
    contains a string with "Prometheus" (case-insensitive).
  - When the stub previous-log call raises `PreviousLogsUnavailableError`, the incident
    completes using the current log and `Evidence.warnings` contains a fallback notice.
  - `KUBERNETES_MODE=fake` still produces the same final incident status as Phase 1.

  No new test makes a real network call.

  Confirm exit criteria manually on the kind cluster after `make victims-up`:
  - Incidents appear for `memory-zombie`, `crash-wraith`, and `cursed-release` within
    5 minutes.
  - Each incident's evidence has non-empty `pod`, `logs`, and `events` fields drawn
    from the real cluster.

  *Covers: R8, exit criteria*

## Notes

- P2-T06 is a split task: Kiro delivers the cluster manifests and Helm values patch;
  Claude delivers the webhook bearer-token guard inside P2-T04.
- Exit criteria require a running kind cluster. `make backend-check` must pass without
  one; the cluster is used only for the manual verification step in P2-T07.
- DRY_RUN stays true throughout Phase 2. No write method is exercised.
- `KUBERNETES_MODE=fake` is the default, so CI stays green without a cluster.

## Exit criteria

After `make victims-up` on the kind cluster with `KUBERNETES_MODE=real`:

1. A real incident appears in the Argus dashboard within about 5 minutes for each of
   `memory-zombie`, `crash-wraith`, and `cursed-release`.
2. Each incident's evidence contains non-empty `pod`, `logs`, and `events` fields drawn
   from the real cluster.
3. `memory-zombie` evidence shows `last_termination_reason=OOMKilled`.
4. `crash-wraith` evidence shows `waiting_reason=CrashLoopBackOff` or a BackOff event.
5. `cursed-release` evidence shows an ImagePullBackOff or ErrImagePull event.
6. `make backend-check` passes (ruff, mypy strict, full pytest suite).
7. CI is green.

Tag: `phase-2-monitoring`
