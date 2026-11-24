# Implementation Plan: Phase 2 — Real Monitoring

## Overview

A task is done only when `make backend-check` passes (ruff, mypy strict, full pytest
suite) for backend tasks, or `make frontend-check` passes for frontend tasks.

Task IDs and owners follow `.kiro/steering/roadmap.md`. Kiro generated this spec from
the roadmap. Review checked it against the code and safety rules before implementation.

`KUBERNETES_MODE=fake` stays the default, so the test suite and CI need no cluster.
DRY_RUN stays true throughout Phase 2; no write method is implemented or exercised.

## Task Dependency Graph

```json
{
  "waves": [
    {
      "id": 1,
      "tasks": ["1", "3", "5"],
      "note": "The client interface, the Prometheus client and the alert rules do not depend on each other"
    },
    {
      "id": 2,
      "tasks": ["2", "4"],
      "note": "The resolver and the evidence builder need the data shapes of task 1 and the metrics of task 3"
    },
    {
      "id": 3,
      "tasks": ["6", "7"],
      "note": "Routing needs the alert rules; the node needs the clients, the resolver and the builder"
    }
  ]
}
```

## Tasks

- [x] 1. **P2-T01 — KubernetesClient interface, fake and real implementation** *(owner: implementation)*

  Turn `KubernetesClient` into an abstract base class. The public read methods are
  final: each applies the namespace guard and then calls the `_`-prefixed method an
  implementation provides. The four write methods stay the refusing stubs of Phase 1.

  Move the built-in data to `FakeKubernetesClient` (`kubernetes_fake.py`) and reshape it
  to match what the kind cluster reports: phase `Running` with a waiting container for
  a crash loop, phase `Pending` for an image-pull failure, owner references, a
  Deployment and ReplicaSets per victim, and two pods for `cursed-release`.

  Implement `RealKubernetesClient` (`kubernetes_real.py`) on the official client:
  - credentials: in-cluster first, then kubeconfig with `KUBERNETES_CONTEXT`;
    `KubernetesConfigError` when neither works; connection retries off;
  - every call on a worker thread with `KUBERNETES_TIMEOUT_SECONDS`;
    `KubernetesTimeoutError` or `KubernetesApiError` on failure;
  - `list_pods` (container state, waiting reason, last termination, exit code, owner),
    `get_pod_logs`, `get_pod_logs_previous` (`PreviousLogsUnavailableError`),
    `get_events`, `get_deployment` (`None` for 404), `get_replicasets`;
  - names validated with `is_valid_object_name` before use.

  Add `Clients`, `build_clients` and `get_kubernetes_client` (`clients.py`), and the
  settings `KUBERNETES_MODE`, `KUBERNETES_CONTEXT`, `KUBERNETES_TIMEOUT_SECONDS`.
  Build the clients once at startup and pass them to the agent runs.

  Tests: `test_kubernetes.py`, `test_kubernetes_fake.py`, `test_kubernetes_real.py`
  (against `tests/kube_fixtures.py`, the recorded cluster), `test_clients.py`.
  Property: any unwatched namespace is refused by every read of both implementations,
  and the real client makes no API call.

  *Covers: R1, R2, R9.1, R9.2, R9.5*

- [x] 2. **P2-T02 — Deployment resolver** *(owner: implementation)*

  `resolve_deployment(target, pods, replicasets)`: pod → ReplicaSet → Deployment through
  owner references, falling back to the `app` label and then to the pod naming scheme.
  `pods_of_deployment` returns the members of a Deployment the same way.
  `find_target_pod` picks the pod an incident is about: the exact pod named by the
  alert, otherwise the Deployment's pod that shows the most trouble.

  When the cluster has no Deployment for the target, `collect_evidence` sets
  `deployment_missing` and `propose_fix` proposes nothing.

  Tests: `test_kubernetes_fake.py` (resolver, members), `test_evidence.py` (pod choice),
  `test_collect_evidence.py` (missing Deployment).

  *Covers: R3*

- [x] 3. **P2-T03 — Prometheus client** *(owner: implementation)*

  Create `app/integrations/prometheus.py`: the `MetricsClient` interface with the
  namespace guard, `PrometheusClient` (four concurrent instant queries through
  `httpx.AsyncClient`, bounded by `PROMETHEUS_TIMEOUT_SECONDS`) and `FakeMetricsClient`
  (built-in numbers for the victims).

  `get_metrics` never raises for anything Prometheus does: unreachable, timeout, HTTP
  error and malformed answers give no metrics and one warning; a single empty or failed
  query leaves that metric empty and names it. Queries are built only from valid
  Kubernetes names. The URL never appears in a warning or a log line.

  Add `PROMETHEUS_TIMEOUT_SECONDS` and the `PROMETHEUS_URL` check.

  Tests: `test_prometheus.py` with `httpx.MockTransport`. Property: only valid names
  ever reach a query.

  *Covers: R4, R9.3, R9.6*

- [x] 4. **P2-T04 — Evidence builder: redaction, truncation, Deployment and metrics** *(owner: implementation)*

  Create `app/integrations/redaction.py` with `redact_secrets`: authorization headers,
  bearer tokens, credentials in URLs, values of keys that name a secret, command-line
  flags, tokens with a well-known shape, private key blocks. Idempotent.

  Extend `app/agents/evidence.py`: pod status next to the phase, container, exit code
  and waiting message; the Deployment with resources and the 5 newest revisions; the
  metrics; the log source; at most 200 log lines and 16,000 characters; the 20 newest
  events. Redaction runs before truncation and also covers event and container messages.

  Update `app/agents/patterns.py` to read the pod status instead of the phase, to
  propose a memory limit derived from the current one, to recognise memory close to the
  limit, and to propose no rollback when the Deployment has no earlier revision.

  Tests: `test_redaction.py` (properties: no recognised secret survives; idempotence),
  `test_evidence.py`.

  *Covers: R5*

- [x] 5. **P2-T05 — Alert rules** *(owner: implementation; assigned to Kiro in the first roadmap)*

  Create `cluster/monitoring/argus-alert-rules.yaml`: a `PrometheusRule` in namespace
  `monitoring` with `ArgusContainerOOMKilled`, `ArgusContainerCrashLooping`,
  `ArgusContainerImagePullFailed` and `ArgusContainerMemoryNearLimit` for namespace
  `crypt`. Labels `namespace`, `pod`, `container`, `severity`. `make monitoring-up`
  applies it after the chart.

  Verify on the kind cluster that each rule loads and fires for its victim.

  *Covers: R6, R10.1*

- [x] 6. **P2-T06 — Alertmanager routing and the webhook** *(owner: implementation; manifests assigned to Kiro in the first roadmap)*

  Manifests: `cluster/monitoring/alertmanager-values.yaml` with the `argus` receiver
  (`http://host.docker.internal:8000/api/v1/webhooks/alertmanager`), the route for the
  Argus alerts of `crypt`, and the inhibit rule that holds the crash-loop and
  memory alerts back for an OOM-killed container. The Linux address and the way to pass
  a token are documented in the file. `make monitoring-up` passes it to Helm.

  Backend (`app/api/webhooks.py`): `WEBHOOK_TOKEN` as a bearer token checked before the
  payload; one incident per problem (open incident for the same Deployment, or the same
  alert occurrence already handled); alerts with an invalid target name are skipped.

  Tests: `test_webhook.py`.

  Verify on the kind cluster that an alert reaches the webhook and creates an incident.

  *Covers: R7, R9.4*

- [x] 7. **P2-T07 — collect_evidence with the real clients** *(owner: implementation; UI part assigned to Kiro in the first roadmap)*

  `collect_evidence` reads through the clients it is given: pod list (required), then
  ReplicaSets, Deployment, log, events (optional: a failure becomes a warning) and
  metrics. It chooses the log of the container run that crashed.

  Add `make dev-cluster` and `make prometheus-forward`; report `kubernetesMode` in
  `GET /api/v1/health`.

  UI (plain, Phase 1 styling): show the pod status instead of the phase, the container
  and exit code, the Deployment with its revisions, the metrics, the source of the log,
  and where the data comes from.

  Tests: `test_collect_evidence.py` (property: any combination of failing optional reads
  still yields evidence with a warning each), `test_phase2_integration.py` (the whole
  application in real mode over the recorded cluster), frontend tests.

  Confirm the exit criteria on the kind cluster with `make dev-cluster`.

  *Covers: R8, R10.2, R10.3, R10.4*

## Notes

- Tasks 1, 2 and 4 are built in one commit: reshaping the fake data to match a real
  cluster changes what the evidence builder and the pattern rules read, so the three
  cannot pass the gate separately.
- The gate never needs a cluster. The cluster is used only for the manual checks in
  tasks 5, 6 and 7.
- Nothing in this phase writes to the cluster. With `DRY_RUN=false` a fix still fails
  with `NotImplementedError` until Phase 4.

## Exit criteria

After `make cluster-up`, `make monitoring-up`, `make victims-up` and `make dev-cluster`:

1. An incident appears in the dashboard within about 5 minutes for each of
   `memory-zombie`, `crash-wraith` and `cursed-release`, and only one for each.
2. Each incident's evidence has the real pod, its events and the Deployment.
3. `memory-zombie` shows `lastTerminationReason: OOMKilled`, exit code 137 and the
   64Mi limit; Argus proposes `set_memory_limit` and waits for approval.
4. `crash-wraith` shows status `CrashLoopBackOff` with phase `Running` and exit code 1.
5. `cursed-release` shows status `ImagePullBackOff`, both revisions, and a proposed
   rollback that waits for approval.
6. Approving a fix changes nothing in the cluster (dry run).
7. `make backend-check` and `make frontend-check` pass; CI is green.

Tag: `phase-2-monitoring`
