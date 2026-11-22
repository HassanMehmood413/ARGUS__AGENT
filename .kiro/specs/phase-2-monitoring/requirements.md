# Requirements Document

## Introduction

Phase 2 of Argus Agent connects the system to a real Kubernetes cluster and a real
Prometheus instance. When victim apps in the `crypt` namespace break, Alertmanager
routes their alerts to the Argus webhook, and the agent collects genuine pod state,
logs, events, revision history and metrics as evidence. The LLM remains FakeLLM and
DRY_RUN stays true throughout this phase; no fix is ever applied. The exit criterion is
that real incidents appear within about 5 minutes for memory-zombie, crash-wraith and
cursed-release, each carrying correct real evidence, and exactly one incident per app.

## Glossary

- **KubernetesClient**: the interface through which all Kubernetes reads (and later
  writes) flow; enforces the namespace guard on every call.
- **FakeKubernetesClient**: the implementation that returns built-in data for the four
  victim apps; the default (`KUBERNETES_MODE=fake`). Its data has the same shape a real
  cluster reports.
- **RealKubernetesClient**: the implementation that calls the Kubernetes API; active
  when `KUBERNETES_MODE=real`.
- **KUBERNETES_MODE**: the setting that selects the cluster data source, `fake` (default)
  or `real`. It selects the Kubernetes client and the metrics client together.
- **KUBERNETES_CONTEXT**: the kubeconfig context the real client uses, so Argus cannot
  read a cluster the operator did not mean.
- **Clients**: the pair of Kubernetes client and metrics client an application instance
  uses. Built once at startup and passed to every agent run.
- **Deployment resolver**: logic that walks pod → owning ReplicaSet → owning Deployment
  to find the Deployment name when an alert only carries a pod name.
- **MetricsClient**: the interface for workload metrics. `PrometheusClient` queries the
  Prometheus HTTP API; `FakeMetricsClient` returns built-in numbers for the victims.
- **Evidence**: the compact `Evidence` object that the `collect_evidence` node produces
  and the runner stores on the incident; contains pod state, the Deployment with its
  revision history, a log tail, Kubernetes events, Prometheus metrics, and warnings for
  anything that could not be collected.
- **Evidence builder**: the function that assembles an Evidence object from the raw
  data returned by the clients.
- **Pod status**: the pod in one word as `kubectl get pods` shows it (for example
  `CrashLoopBackOff`). It differs from the pod **phase**: a crash-looping pod has phase
  `Running`, a pod that cannot pull its image has phase `Pending`.
- **Redaction**: removing secrets (tokens, passwords, API keys, authorization headers,
  private keys) from text that came out of the cluster, before it is stored or shown.
- **PrometheusRule**: a Kubernetes custom resource that defines alerting rules evaluated
  by the Prometheus Operator.
- **Alertmanager routing**: configuration that sends matching alerts from Alertmanager
  to the Argus webhook URL.
- **Victim app**: a demo workload in namespace `crypt` that breaks on purpose:
  `memory-zombie` (OOMKilled), `crash-wraith` (CrashLoopBackOff), `cursed-release`
  (image that cannot be pulled), `healthy-ghost` (always healthy).
- **WEBHOOK_TOKEN**: an optional secret; when set, the webhook requires it as a bearer
  token in the `Authorization` header.
- **Alert occurrence**: one firing period of one alert, identified by the alert's
  fingerprint together with the time it started firing.

## Requirements

### R1 — Kubernetes client interface

**User Story:** As a developer, I want KubernetesClient to be an interface so that the
fake and real implementations are interchangeable and tests never touch a real cluster.

#### Acceptance Criteria

1. THE KubernetesClient SHALL be an abstract base class with the read methods
   `list_pods`, `get_pod_logs`, `get_pod_logs_previous`, `get_events`, `get_deployment`
   and `get_replicasets`, and the write methods `restart_deployment`,
   `rollback_deployment`, `scale_deployment` and `set_memory_limit`.
2. WHEN `KUBERNETES_MODE=fake`, THE System SHALL use FakeKubernetesClient, which serves
   built-in data for the four victim apps and never opens a network connection.
3. WHEN `KUBERNETES_MODE=real`, THE System SHALL use RealKubernetesClient, which calls
   the Kubernetes API.
4. THE System SHALL default to `KUBERNETES_MODE=fake` so that tests and the offline demo
   run without a cluster.
5. THE KubernetesClient base class SHALL enforce the namespace guard for every
   implementation: each public read method is final, raises `NamespaceNotWatchedError`
   for a namespace outside `WATCHED_NAMESPACES`, and only then calls the implementation.
6. THE RealKubernetesClient SHALL apply a timeout of `KUBERNETES_TIMEOUT_SECONDS`
   (default 10) to every Kubernetes API call and SHALL not retry a failed connection.
7. WHEN a RealKubernetesClient call exceeds its timeout, THE RealKubernetesClient SHALL
   raise `KubernetesTimeoutError`; WHEN the cluster rejects a call or cannot be reached,
   it SHALL raise `KubernetesApiError`.
8. WHEN `KUBERNETES_MODE=real`, THE RealKubernetesClient SHALL load cluster credentials
   from the in-cluster service account when available and otherwise from the kubeconfig
   file, using the context named by `KUBERNETES_CONTEXT` when it is set.
9. WHEN no cluster credentials can be loaded, THE System SHALL raise
   `KubernetesConfigError` at startup and SHALL not serve any request.
10. THE write methods of both implementations SHALL remain refusing stubs in this phase:
    `DryRunError` when `DRY_RUN=true`, `NotImplementedError` when `DRY_RUN=false`.
11. THE RealKubernetesClient SHALL refuse a pod or object name that is not a valid
    Kubernetes object name before placing it in a request or a field selector.

### R2 — Real Kubernetes reads

**User Story:** As an on-call engineer, I want Argus to read real pod state so that the
evidence reflects what is actually happening in the cluster.

#### Acceptance Criteria

1. THE RealKubernetesClient SHALL return, for every pod in the requested namespace, the
   phase, the container state (running, waiting or terminated), the waiting reason and
   message, the last termination reason and exit code, the restart count, readiness,
   the image, the node name, the labels and the owner reference.
2. THE System SHALL report a pod's status separately from its phase: a pod with phase
   `Running` whose container waits with reason `CrashLoopBackOff` has status
   `CrashLoopBackOff`, and the pattern rules SHALL read the status, not the phase.
3. WHERE a pod has several containers, THE RealKubernetesClient SHALL describe the pod
   through the container that explains its state: a container waiting with a problem
   first, then the container with the most restarts. An init container that has not
   finished is considered together with the main containers.
4. THE RealKubernetesClient SHALL fetch the last 200 lines of a container log.
5. WHEN the log of a container's previous run cannot be read, THE RealKubernetesClient
   SHALL raise `PreviousLogsUnavailableError`.
6. THE RealKubernetesClient SHALL return the Kubernetes events about a named object in
   the requested namespace, oldest first.
7. THE RealKubernetesClient SHALL return a Deployment's current revision, replica
   counts and the containers of its pod template with their memory and CPU limits and
   requests, or nothing when no Deployment has that name.
8. THE RealKubernetesClient SHALL return the ReplicaSets of a namespace with their
   revision (`deployment.kubernetes.io/revision`), owning Deployment, images and ready
   replicas.

### R3 — Deployment resolver

**User Story:** As an on-call engineer, I want Argus to identify the owning Deployment
from an alert's pod label so that every proposed fix targets the right resource.

#### Acceptance Criteria

1. WHEN an alert carries a pod name rather than a Deployment name, THE Deployment
   resolver SHALL walk from the pod to its owning ReplicaSet and then to the owning
   Deployment using owner references.
2. WHEN the owner chain cannot be followed, THE Deployment resolver SHALL fall back to
   the pod's `app` label and then to the naming scheme of Deployment-managed pods.
3. THE Deployment resolver SHALL behave the same for both client implementations: the
   fake data carries owner references and ReplicaSets, so it takes the same path.
4. WHEN an alert names a Deployment, THE System SHALL investigate the pod of that
   Deployment that shows the most trouble, not the first pod listed; a Deployment in a
   failed rollout still has healthy pods from the previous revision.
5. WHEN the cluster has no Deployment for the target, THE System SHALL record that in
   the evidence and SHALL propose no fix, because every allowlisted action changes a
   Deployment.

### R4 — Prometheus client

**User Story:** As an on-call engineer, I want Argus to include CPU and memory metrics
in the evidence so that the diagnosis has quantitative context beyond pod events.

#### Acceptance Criteria

1. THE PrometheusClient SHALL query the Prometheus HTTP API for CPU usage (millicores),
   memory usage (bytes), memory limit (bytes) and restart rate (restarts per minute),
   summed over the pods of a Deployment.
2. THE PrometheusClient SHALL apply a timeout of `PROMETHEUS_TIMEOUT_SECONDS`
   (default 10) to every Prometheus query.
3. WHEN Prometheus is unreachable, times out or returns an error, THE PrometheusClient
   SHALL return no metrics and one warning, and SHALL never raise; the investigation
   continues with the Kubernetes data.
4. WHEN a single query returns no data or fails, THE PrometheusClient SHALL leave that
   metric empty, keep the others, and name the missing metrics in a warning.
5. THE PrometheusClient SHALL build a query only from names that are valid Kubernetes
   object names; for any other name it SHALL send no query.
6. THE PrometheusClient SHALL send no Argus secret to Prometheus, and a warning or log
   line SHALL never contain the Prometheus URL, which may hold credentials.
7. THE System SHALL never make a real HTTP call to Prometheus in the test suite; all
   Prometheus responses SHALL be provided through a mock transport.
8. WHEN `KUBERNETES_MODE=fake`, THE System SHALL use FakeMetricsClient, which returns
   built-in metrics for the victim apps and nothing for any other workload.
9. EVERY MetricsClient SHALL raise `NamespaceNotWatchedError` for a namespace outside
   `WATCHED_NAMESPACES` before reading anything.

### R5 — Evidence builder

**User Story:** As an on-call engineer, I want the evidence object to be compact and
clean so that the LLM and the UI both receive only the information needed to diagnose
the incident.

#### Acceptance Criteria

1. THE Evidence builder SHALL produce exactly one `Evidence` object per incident from
   the data returned by KubernetesClient and MetricsClient.
2. THE Evidence builder SHALL keep at most the last 200 lines and the last 16,000
   characters of the container log.
3. THE Evidence builder SHALL redact secrets from log text, event messages and container
   messages before storing them: authorization headers, bearer tokens, credentials in
   URLs, values of keys that name a secret, tokens with a well-known shape and private
   key blocks SHALL be replaced with the literal string `[REDACTED]`.
4. FOR ANY secret placed in one of the recognised forms anywhere in a log, THE redacted
   text SHALL not contain that secret (property test), and redaction SHALL be
   idempotent.
5. THE Evidence builder SHALL redact before it truncates, so that cutting a text can
   never expose part of a secret.
6. THE Evidence builder SHALL include every warning accumulated during collection in
   `Evidence.warnings`.
7. WHEN no pod matches the alert target, THE Evidence builder SHALL set `Evidence.pod`
   to `None` and add a warning to `Evidence.warnings`.
8. THE Evidence builder SHALL include the Deployment with its containers, resources and
   at most the 5 newest revisions, and at most the 20 newest events.
9. THE Evidence SHALL record which container run the log comes from: the current run,
   the previous run, or none.

### R6 — Alert rules

**User Story:** As an on-call engineer, I want Prometheus to alert on the known failure
modes of the victim apps so that real incidents fire within minutes of a victim
breaking.

#### Acceptance Criteria

1. THE PrometheusRule for namespace `crypt` SHALL define `ArgusContainerCrashLooping`:
   fires when a container has been in `CrashLoopBackOff` for 2 minutes.
2. THE PrometheusRule for namespace `crypt` SHALL define `ArgusContainerOOMKilled`:
   fires when a container's last termination reason is `OOMKilled` and it has restarted
   in the last 10 minutes.
3. THE PrometheusRule for namespace `crypt` SHALL define `ArgusContainerImagePullFailed`:
   fires when a container has been waiting with `ImagePullBackOff`, `ErrImagePull` or
   `InvalidImageName` for 1 minute.
4. THE PrometheusRule for namespace `crypt` SHALL define `ArgusContainerMemoryNearLimit`:
   fires when a container's memory usage has exceeded 90% of its memory limit for
   2 minutes.
5. EVERY alert SHALL carry the labels `namespace`, `pod`, `container` and `severity`
   (`warning` or `critical`), and no label that changes when a monitoring component
   restarts.
6. THE rule for the more specific cause SHALL fire before the general one, so that the
   inhibit rule of R7.6 can hold the general alert back.

### R7 — Alertmanager routing and the webhook

**User Story:** As an on-call engineer, I want Alertmanager to deliver the alerts of the
crypt namespace to the Argus webhook so that incidents are created automatically, once
per problem.

#### Acceptance Criteria

1. THE Alertmanager configuration SHALL route the Argus alerts of namespace `crypt` to
   the Argus webhook at `http://host.docker.internal:8000/api/v1/webhooks/alertmanager`,
   which reaches a backend running on the host under Docker Desktop.
2. THE configuration file SHALL document the alternative for Linux, where
   `host.docker.internal` does not exist inside kind.
3. WHERE `WEBHOOK_TOKEN` is set, THE webhook endpoint SHALL require a matching bearer
   token in the `Authorization` header and SHALL return HTTP 401 otherwise, before the
   payload is validated.
4. WHERE `WEBHOOK_TOKEN` is not set, THE webhook endpoint SHALL accept requests without
   authentication.
5. THE `WEBHOOK_TOKEN` setting SHALL be a `SecretStr`, SHALL be compared in constant
   time, and SHALL never appear in a log line or a response.
6. THE Alertmanager configuration SHALL inhibit `ArgusContainerCrashLooping` and
   `ArgusContainerMemoryNearLimit` for a container whose `ArgusContainerOOMKilled`
   alert is firing.
7. WHEN an incident for the same Deployment is still open, THE webhook SHALL count a
   further firing alert as a duplicate and create nothing.
8. WHEN the same alert occurrence was already handled by an incident that did not end
   `failed`, THE webhook SHALL count the alert as a duplicate; WHEN the earlier incident
   failed, or the alert started firing at a different time, it SHALL create a new
   incident.
9. THE webhook SHALL skip an alert whose target cannot be a Kubernetes object name.

### R8 — collect_evidence node with real data

**User Story:** As an on-call engineer, I want the collect_evidence node to use real
Kubernetes and Prometheus data when KUBERNETES_MODE=real so that every investigation
starts from facts, not fakes.

#### Acceptance Criteria

1. WHEN `KUBERNETES_MODE=real`, THE `collect_evidence` node SHALL read the cluster
   through RealKubernetesClient and metrics through PrometheusClient.
2. WHEN `KUBERNETES_MODE=fake`, THE flow and the outcome of every Phase 1 scenario SHALL
   be unchanged; the evidence additionally carries the fake Deployment and metrics.
3. THE runner SHALL store the Evidence on the incident when the node finishes, before
   the `analyze` node runs.
4. WHEN the pod list cannot be read, THE run SHALL fail with the cluster's error,
   because there is nothing to investigate.
5. WHEN any other read fails, THE `collect_evidence` node SHALL record a warning naming
   what is missing and continue with partial evidence; it SHALL NOT fail the incident.
6. THE System SHALL build the clients once at application startup and pass them to
   every agent run, the graph and the node, next to the `Settings` object.
7. WHEN the container has restarted and is running again, THE node SHALL read the log of
   the previous run; WHEN that log cannot be read, it SHALL use the current log and
   record a warning.
8. WHEN the container has never started, THE node SHALL not request a log and SHALL
   record why there is none.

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
5. THE Settings object SHALL include `KUBERNETES_CONTEXT` (default empty, meaning the
   current context of the kubeconfig file).
6. THE `PROMETHEUS_URL` setting SHALL be rejected unless it starts with `http://` or
   `https://`.
7. EVERY new setting SHALL be listed in `backend/.env.example` with a comment and a safe
   default value, and in the settings table of the README.

### R10 — Running against the local cluster

**User Story:** As a developer, I want one command that runs Argus against the local
cluster so that I can see real incidents appear without wiring anything by hand.

#### Acceptance Criteria

1. `make monitoring-up` SHALL install the Alertmanager routing and apply the alert
   rules, and SHALL be safe to run again.
2. `make dev-cluster` SHALL start the backend with `KUBERNETES_MODE=real` against the
   `kind-argus` context, the frontend, and a port-forward to the cluster's Prometheus.
3. `GET /api/v1/health` SHALL report the mode as `kubernetesMode`.
4. THE dashboard SHALL show the pod status (not the phase), the Deployment with its
   revisions, the metrics and the source of the log.
