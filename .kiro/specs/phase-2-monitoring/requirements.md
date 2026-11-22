# Requirements Document

## Introduction

Phase 2 of Argus Agent connects the system to a real Kubernetes cluster and a real
Prometheus instance. When victim apps in the `crypt` namespace break, Alertmanager
routes their alerts to the Argus webhook, and the agent collects genuine pod state,
logs, and metrics as evidence. The LLM remains FakeLLM and DRY_RUN stays true
throughout this phase; no fix is ever applied. The exit criterion is that real
incidents appear within about 5 minutes for memory-zombie, crash-wraith, and
cursed-release, each carrying correct real evidence.

## Glossary

- **KubernetesClient**: the interface through which all Kubernetes reads (and later
  writes) flow; enforces namespace guard and timeout on every call.
- **FakeKubernetesClient**: the Phase 1 implementation of KubernetesClient that returns
  canned data; still the default when `KUBERNETES_MODE=fake`.
- **RealKubernetesClient**: the new Phase 2 implementation that calls the real
  Kubernetes API; active when `KUBERNETES_MODE=real`.
- **KUBERNETES_MODE**: a new setting that selects which KubernetesClient implementation
  the app uses: `fake` (default) or `real`.
- **Deployment resolver**: logic that walks pod → owning ReplicaSet → owning Deployment
  to find the Deployment name when an alert only carries a pod name.
- **PrometheusClient**: the new module that queries the Prometheus HTTP API for CPU
  usage, memory usage vs limit, and restart rate for a deployment.
- **Evidence**: the compact `Evidence` object that the `collect_evidence` node stores on
  the incident; contains pod state, truncated logs, Kubernetes events, Prometheus
  metrics, and warnings for anything that could not be collected.
- **Evidence builder**: the function that assembles an Evidence object from raw data
  returned by KubernetesClient and PrometheusClient.
- **Redaction**: the process of removing secrets (tokens, passwords, API keys, bearer
  headers) from log text before it is stored or shown.
- **PrometheusRule**: a Kubernetes CRD that defines alerting rules evaluated by the
  Prometheus Operator.
- **Alertmanager routing**: configuration that sends matching alerts from Alertmanager
  to the Argus webhook URL.
- **Victim app**: a demo workload in namespace `crypt` that breaks on purpose:
  `memory-zombie` (OOMKilled), `crash-wraith` (CrashLoopBackOff), `cursed-release`
  (bad image pull), `healthy-ghost` (always healthy).
- **WEBHOOK_TOKEN**: an optional secret; when set, the webhook requires it as a bearer
  token in the `Authorization` header.
- **CrashLoopBackOff**: a Kubernetes waiting reason indicating a container is crashing
  repeatedly. Real pods report `phase=Running` with this reason in the container's
  waiting state rather than as the pod phase.
- **OOMKilled**: a Kubernetes termination reason indicating the container was killed by
  the kernel for exceeding its memory limit.

## Requirements

### R1 — Kubernetes client interface

**User Story:** As a developer, I want KubernetesClient to be an interface so that the
fake and real implementations are interchangeable and tests never touch a real cluster.

#### Acceptance Criteria

1. THE KubernetesClient SHALL be defined as an abstract base class (or Protocol) with
   the method signatures `list_pods`, `get_pod_logs`, `get_pod_logs_previous`,
   `get_events`, `get_deployment`, `get_replicasets`, `get_deployment_revision_history`,
   and the write methods `restart_deployment`, `rollback_deployment`,
   `scale_deployment`, `set_memory_limit`.
2. WHEN `KUBERNETES_MODE=fake`, THE System SHALL use FakeKubernetesClient, which returns
   the existing canned Phase 1 data unchanged.
3. WHEN `KUBERNETES_MODE=real`, THE System SHALL use RealKubernetesClient, which calls
   the Kubernetes API.
4. THE System SHALL default to `KUBERNETES_MODE=fake` so that tests and the offline demo
   run without a cluster.
5. THE KubernetesClient interface SHALL enforce the namespace guard on every read method
   before making any call, raising `NamespaceNotWatchedError` for namespaces not in
   `WATCHED_NAMESPACES`.
6. THE RealKubernetesClient SHALL apply a per-call timeout of at most
   `KUBERNETES_TIMEOUT_SECONDS` (default 10) to every Kubernetes API call.
7. WHEN a RealKubernetesClient call exceeds its timeout, THE RealKubernetesClient SHALL
   raise a `KubernetesTimeoutError` and the caller SHALL record a warning in the
   evidence instead of failing the incident.
8. WHEN `KUBERNETES_MODE=real`, THE RealKubernetesClient SHALL load cluster credentials
   from the in-cluster service account when available, and fall back to the kubeconfig
   file otherwise.

### R2 — Real Kubernetes reads

**User Story:** As an on-call engineer, I want Argus to read real pod state so that the
evidence reflects what is actually happening in the cluster.

#### Acceptance Criteria

1. THE RealKubernetesClient SHALL return the current phase, container states (waiting
   reason, last termination reason and exit code), restart count, image, node name, and
   labels for every pod in the requested namespace.
2. WHEN a pod's phase is `Running` and a container's waiting reason is `CrashLoopBackOff`,
   THE Evidence builder SHALL map this to `last_termination_reason=CrashLoopBackOff` in
   `PodEvidence` so that the pattern detector recognises it correctly.
3. THE RealKubernetesClient SHALL fetch the last 200 lines of the current container log
   for the target pod.
4. WHEN fetching the previous container log fails with an "unable to retrieve container
   logs" error, THE RealKubernetesClient SHALL fall back to the current log and THE
   Evidence builder SHALL record a warning in `Evidence.warnings`.
5. THE RealKubernetesClient SHALL return all Kubernetes events for the target pod within
   the requested namespace.
6. THE RealKubernetesClient SHALL fetch the Deployment spec, the owning ReplicaSet list,
   and ReplicaSet annotations (including `deployment.kubernetes.io/revision`) for a named
   Deployment.

### R3 — Deployment resolver

**User Story:** As an on-call engineer, I want Argus to identify the owning Deployment
from an alert's pod label so that every proposed fix targets the right resource.

#### Acceptance Criteria

1. WHEN an alert carries a pod name rather than a Deployment name, THE Deployment
   resolver SHALL walk from the pod to its owning ReplicaSet and then to the owning
   Deployment using `ownerReferences`.
2. THE Deployment resolver SHALL enforce the namespace guard before reading any resource.
3. WHEN no owning Deployment can be found via `ownerReferences`, THE Deployment resolver
   SHALL fall back to matching the pod's `app` label against Deployment names.
4. WHEN `KUBERNETES_MODE=fake`, THE Deployment resolver SHALL use the existing
   `deployment_name_for` helper so that no logic change is visible to the rest of the
   agent.

### R4 — Prometheus client

**User Story:** As an on-call engineer, I want Argus to include CPU and memory metrics
in the evidence so that the diagnosis has quantitative context beyond pod events.

#### Acceptance Criteria

1. THE PrometheusClient SHALL query the Prometheus HTTP API for CPU usage (millicores),
   memory usage (bytes), memory limit (bytes), and restart rate (restarts per minute)
   for a named deployment.
2. THE PrometheusClient SHALL apply a timeout of at most `PROMETHEUS_TIMEOUT_SECONDS`
   (default 10) to every Prometheus HTTP call.
3. WHEN the Prometheus API is unreachable or returns an error, THE PrometheusClient
   SHALL return an empty metrics result and THE Evidence builder SHALL record a warning
   in `Evidence.warnings` without failing the incident.
4. WHERE `WEBHOOK_TOKEN` is set, THE PrometheusClient SHALL send it as a bearer token
   in its HTTP requests to Prometheus.
5. THE PrometheusClient SHALL include the Prometheus metrics in the Evidence object under
   a `metrics` field, with `None` for each metric that could not be fetched.
6. THE System SHALL never make a real HTTP call to Prometheus in the test suite; all
   Prometheus responses SHALL be provided via fakes or recorded fixtures.

### R5 — Evidence builder

**User Story:** As an on-call engineer, I want the evidence object to be compact and
clean so that the LLM and the UI both receive only the information needed to diagnose
the incident.

#### Acceptance Criteria

1. THE Evidence builder SHALL produce exactly one `Evidence` object per incident from
   the data returned by KubernetesClient and PrometheusClient.
2. THE Evidence builder SHALL truncate the container log to the last 200 lines before
   storing it.
3. THE Evidence builder SHALL redact secrets from log text before storing: any value
   matching a bearer token, password field, API key pattern, or Authorization header
   SHALL be replaced with the literal string `[REDACTED]`.
4. WHEN a Hypothesis-generated log string contains a secret of the form matching the
   redaction patterns, THE Evidence builder SHALL not store that secret in the
   `Evidence.logs` field after redaction (property test).
5. THE Evidence builder SHALL include any warnings accumulated during collection
   (previous log fallback, Prometheus unavailable, pod not found) in `Evidence.warnings`.
6. WHEN no pod matches the alert target, THE Evidence builder SHALL set `Evidence.pod`
   to `None` and add a warning to `Evidence.warnings`.

### R6 — Alert rules

**User Story:** As an on-call engineer, I want Prometheus to alert on the four known
failure modes of the victim apps so that real incidents fire within minutes of a
victim breaking.

#### Acceptance Criteria

1. THE PrometheusRule CRD for namespace `crypt` SHALL define an alert for
   `CrashLoopBackOff`: fires when a container's restart count has increased at least
   once in the last 5 minutes.
2. THE PrometheusRule CRD for namespace `crypt` SHALL define an alert for `OOMKilled`:
   fires when a container's last termination reason is `OOMKilled`.
3. THE PrometheusRule CRD for namespace `crypt` SHALL define an alert for
   `ImagePullBackOff` or `ErrImagePull`: fires when a pod is stuck waiting with either
   reason.
4. THE PrometheusRule CRD for namespace `crypt` SHALL define an alert for memory above
   90% of limit: fires when a container's memory usage exceeds 90% of its configured
   memory limit.
5. EVERY alert in the PrometheusRule CRD SHALL carry both a `namespace` label matching
   `crypt` and a `severity` label (`warning` or `critical`).
6. EVERY alert in the PrometheusRule CRD SHALL carry an `alertname` label that the
   Alertmanager routing rule can match.

### R7 — Alertmanager routing

**User Story:** As an on-call engineer, I want Alertmanager to deliver every crypt
namespace alert to the Argus webhook so that incidents are created automatically.

#### Acceptance Criteria

1. THE Alertmanager configuration SHALL route alerts with `namespace=crypt` to the
   Argus webhook at `http://host.docker.internal:8000/api/v1/webhooks/alertmanager`
   for the kind-on-macOS and kind-on-Windows case.
2. THE Argus webhook documentation SHALL note the Linux alternative
   (`http://172.17.0.1:8000` or the host's bridge IP) for developers running kind on
   Linux.
3. WHERE `WEBHOOK_TOKEN` is set in the backend configuration, THE webhook endpoint SHALL
   require a matching bearer token in the `Authorization` header of every incoming
   Alertmanager request and return HTTP 401 for requests that do not carry it.
4. WHERE `WEBHOOK_TOKEN` is not set, THE webhook endpoint SHALL accept all Alertmanager
   requests without authentication.
5. THE `WEBHOOK_TOKEN` setting SHALL be a `SecretStr` so it is never logged in plain text.

### R8 — collect_evidence node with real data

**User Story:** As an on-call engineer, I want the collect_evidence node to use real
Kubernetes and Prometheus data when KUBERNETES_MODE=real so that every investigation
starts from facts, not fakes.

#### Acceptance Criteria

1. WHEN `KUBERNETES_MODE=real`, THE `collect_evidence` node SHALL call
   RealKubernetesClient and PrometheusClient to populate the Evidence object.
2. WHEN `KUBERNETES_MODE=fake`, THE `collect_evidence` node SHALL call
   FakeKubernetesClient exactly as it does in Phase 1; no behavior change is visible to
   the rest of the agent.
3. THE `collect_evidence` node SHALL store the assembled Evidence on the incident in the
   database before the graph proceeds to the `analyze` node.
4. WHEN any client call fails and a warning is recorded, THE `collect_evidence` node
   SHALL continue the graph with the partial evidence; it SHALL NOT fail the incident.
5. THE System SHALL inject KubernetesClient and PrometheusClient into the
   `collect_evidence` node via the `Settings` object and the app's dependency
   injection, never by constructing them inside the node function.

### R9 — Settings additions

**User Story:** As a developer, I want all new settings documented and defaulted safely
so that the app works correctly without any configuration change.

#### Acceptance Criteria

1. THE Settings object SHALL include `KUBERNETES_MODE` (default `fake`), validated to
   accept only `fake` or `real`.
2. THE Settings object SHALL include `KUBERNETES_TIMEOUT_SECONDS` (default `10`,
   minimum `1`, maximum `120`).
3. THE Settings object SHALL include `PROMETHEUS_TIMEOUT_SECONDS` (default `10`,
   minimum `1`, maximum `120`).
4. THE Settings object SHALL include `WEBHOOK_TOKEN` as a `SecretStr` (default empty,
   meaning no authentication required).
5. EVERY new setting SHALL be listed in `backend/.env.example` with a comment and a
   safe default value.
