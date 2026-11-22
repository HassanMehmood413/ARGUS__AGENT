# Design Document

## Overview

Phase 2 turns `KubernetesClient` into an interface with a fake and a real
implementation, adds a metrics client for Prometheus, extends the `Evidence` model with
the Deployment, its revision history and metrics, adds secret redaction, and passes the
clients into the `collect_evidence` node. On the cluster side it ships `PrometheusRule`
alert rules and the Alertmanager routing. By the end of the phase, a broken victim app
triggers an alert that creates one real incident with real evidence within about
5 minutes.

The LLM stays FakeLLM and DRY_RUN stays true throughout. Nothing is written to the
cluster: both client implementations keep the refusing write stubs of Phase 1.

## Architecture

### Clients

```
app/integrations/kubernetes.py        interface, data shapes, errors, name helpers
  ├── KubernetesClient (ABC)          namespace guard in final read methods
  ├── PodInfo, PodEvent, DeploymentInfo, ReplicaSetInfo, ContainerSpec
  ├── deployment_name_for, resolve_deployment, pods_of_deployment
  └── is_valid_object_name, parse_memory_quantity

app/integrations/kubernetes_fake.py   FakeKubernetesClient: the four demo victims
app/integrations/kubernetes_real.py   RealKubernetesClient: official `kubernetes` client
app/integrations/prometheus.py        MetricsClient (ABC), PrometheusClient, FakeMetricsClient
app/integrations/redaction.py         redact_secrets
app/integrations/clients.py           Clients, build_clients, get_kubernetes_client,
                                      get_metrics_client
```

`KUBERNETES_MODE` selects both clients at once: `fake` gives `FakeKubernetesClient` and
`FakeMetricsClient`, `real` gives `RealKubernetesClient` and `PrometheusClient`. The
real client module is imported only in real mode, so fake mode never loads the
Kubernetes package.

### How the clients reach the node

```
create_app(settings)
  lifespan:  app.state.clients = build_clients(settings)      once per process
     │
  route (webhook, manual trigger, decision):  ClientsDep
     │
  run_agent / resume_agent(..., settings, slots, clients)
     │
  build_graph(settings, checkpointer, clients)
     ├── collect_evidence(state, settings, clients)            reads
     └── apply_fix(state, settings, clients)                   execute_action(client=...)
```

Clients travel the same way as the `Settings` object they were built from. A function
called without clients (a direct call in a test) builds a set from the settings; the
application never does.

### Namespace guard

The guard lives in the base classes, not in the implementations. Each public read method
of `KubernetesClient` is `@final`: it checks the namespace and then calls the
`_`-prefixed method an implementation provides. `MetricsClient.get_metrics` does the
same. An implementation cannot forget the guard, and an unwatched namespace never
reaches the network.

### The fake mirrors a real cluster

The fake data was checked against the kind cluster and reshaped to match it:

- A crash-looping pod has phase `Running`; the failure is in its container state
  (`waiting`, reason `CrashLoopBackOff`, last termination `Error` or `OOMKilled`).
- A pod that cannot pull its image has phase `Pending` and never restarted.
- `cursed-release` has two pods: a healthy one from revision 1 and the broken one from
  revision 2, with two ReplicaSets.
- Every pod has an owner reference to a ReplicaSet owned by its Deployment.

The fake therefore runs through the same resolver, pod selection and pattern rules as
real data.

### Evidence collection

```
list_pods(namespace)                          required: failure fails the run
get_replicasets(namespace)                    optional
   resolve_deployment(target, pods, replicasets)
   find_target_pod(target, deployment, pods, replicasets)
get_deployment | read logs | get_events       optional, concurrent
get_metrics(deployment, namespace, pod names) never raises
   build_evidence(...)
```

Every optional read that fails becomes a warning in the evidence. The namespace guard is
the exception: `NamespaceNotWatchedError` always stops the run.

**Which log is read.** What explains a crash is the log of the run that crashed.

| Container | Log used |
|---|---|
| waiting or terminated | current log (that is the run that crashed) |
| restarted and running again | previous log; if it cannot be read, the current log and a warning |
| never started (`restart_count == 0`, waiting) | none, with a warning saying why; no request is made |
| current log empty, container has restarted | previous log, if there is one |

### Cluster configuration

#### Alert rules (`cluster/monitoring/argus-alert-rules.yaml`)

A `PrometheusRule` named `argus-crypt-victims` in namespace `monitoring`. Expressions
aggregate with `max by (namespace, pod, container)`, so the labels of an alert, and with
them its fingerprint, do not change when kube-state-metrics or the kubelet restarts.

| Alert | Condition | For | Severity |
|---|---|---|---|
| `ArgusContainerOOMKilled` | last terminated reason `OOMKilled` and a restart in the last 10 minutes | 30s | `critical` |
| `ArgusContainerCrashLooping` | waiting reason `CrashLoopBackOff` at any time in the last 5 minutes | 2m | `critical` |
| `ArgusContainerImagePullFailed` | waiting reason `ImagePullBackOff`, `ErrImagePull` or `InvalidImageName` in the last 2 minutes | 1m | `warning` |
| `ArgusContainerMemoryNearLimit` | working set above 90% of the memory limit | 2m | `warning` |

`max_over_time` is used for the waiting reasons because a crash-looping container is
briefly not "waiting" at every restart, which must not reset the alert.

#### Alertmanager routing (`cluster/monitoring/alertmanager-values.yaml`)

Helm values passed to the chart next to `prometheus-values.yaml`. Helm replaces lists as
a whole, so the file repeats the chart's default routes, receivers and inhibit rules.

- Route: `namespace = "crypt"` and `alertname =~ "Argus.+"` go to receiver `argus`,
  grouped by namespace and pod, `group_wait` 10s, `repeat_interval` 1h. Only the Argus
  rules are routed; the stack's own generic alerts for the same pods would open a second
  incident.
- Receiver: webhook `http://host.docker.internal:8000/api/v1/webhooks/alertmanager`,
  `send_resolved: false`.
- Inhibit rule: `ArgusContainerOOMKilled` holds back `ArgusContainerCrashLooping` and
  `ArgusContainerMemoryNearLimit` for the same namespace, pod and container.

The file's comments give the address to use on Linux and how to pass `WEBHOOK_TOKEN`
from a mounted Secret.

## Components and Interfaces

| Component | File | Responsibility |
|---|---|---|
| `KubernetesClient` | `app/integrations/kubernetes.py` | Interface; namespace guard; refusing write stubs |
| `FakeKubernetesClient` | `app/integrations/kubernetes_fake.py` | Built-in data for the four victims; no network |
| `RealKubernetesClient` | `app/integrations/kubernetes_real.py` | Reads pods, logs, events, Deployments, ReplicaSets |
| `MetricsClient`, `PrometheusClient`, `FakeMetricsClient` | `app/integrations/prometheus.py` | CPU, memory and restart metrics for a Deployment |
| `redact_secrets` | `app/integrations/redaction.py` | Removes secrets from cluster text |
| `Clients`, `build_clients` | `app/integrations/clients.py` | Chooses and bundles the clients for the settings |
| `resolve_deployment`, `pods_of_deployment` | `app/integrations/kubernetes.py` | Owner-reference walk; pods of a Deployment |
| `build_evidence`, `find_target_pod`, `clean_log` | `app/agents/evidence.py` | Assembles, redacts and bounds the evidence |
| `collect_evidence` | `app/agents/nodes/collect_evidence.py` | Runs the reads, applies the failure policy |
| `detect`, `diagnose_from_patterns`, `suggest_memory_limit` | `app/agents/patterns.py` | Rules read the pod status, not the phase |
| `require_webhook_token`, `alert_fingerprint` | `app/api/webhooks.py` | Bearer token; one incident per problem |
| Alert rules | `cluster/monitoring/argus-alert-rules.yaml` | Four `PrometheusRule` alerts for `crypt` |
| Alertmanager routing | `cluster/monitoring/alertmanager-values.yaml` | Route, receiver and inhibit rule |

### KubernetesClient

```python
class KubernetesClient(ABC):
    async def list_pods(self, namespace) -> list[PodInfo]
    async def get_pod_logs(self, pod_name, namespace, tail_lines=200, container=None) -> str
    async def get_pod_logs_previous(self, pod_name, namespace, tail_lines=200,
                                    container=None) -> str   # PreviousLogsUnavailableError
    async def get_events(self, namespace, field_selector=None, pod_name=None) -> list[PodEvent]
    async def get_deployment(self, deployment_name, namespace) -> DeploymentInfo | None
    async def get_replicasets(self, namespace, deployment_name=None) -> list[ReplicaSetInfo]
    # writes: restart_deployment, rollback_deployment, scale_deployment, set_memory_limit
```

`get_replicasets` returns the newest revision first; with a Deployment name it returns
that Deployment's revision history.

### RealKubernetesClient

Uses the official `kubernetes` Python client (already in `pyproject.toml`). The client is
synchronous, so every call runs on a worker thread:

```python
async def _call(self, operation, fn, *args, **kwargs):
    def run():
        return fn(*args, _request_timeout=self._timeout, **kwargs)
    try:
        return await asyncio.wait_for(asyncio.to_thread(run), timeout=self._timeout + margin)
    except TimeoutError            -> KubernetesTimeoutError
    except ApiException            -> KubernetesApiError(status=...)
    except urllib3 HTTPError       -> KubernetesTimeoutError or KubernetesApiError
```

- Credentials are loaded once, in the constructor: in-cluster service account first,
  then the kubeconfig with `KUBERNETES_CONTEXT`. Connection retries are switched off so
  a call fails within its timeout.
- urllib3 derives "connection refused" from its connect-timeout class. The client
  reports it as an unreachable cluster, not as a timeout.
- The API objects can be injected (`core_api`, `apps_api`); tests pass stand-ins and no
  credentials are loaded.
- A pod name or object name is validated with `is_valid_object_name` before it is used.
  For events it goes into the field selector `involvedObject.name=<name>`.
- `get_deployment` returns `None` for HTTP 404.

**Container choice.** `map_pod` describes a pod through one container: among the main
containers and any init container that has not finished, the one waiting with a reason
other than `ContainerCreating` / `PodInitializing` wins, then the one with the most
restarts. The image comes from the pod spec. A pod without container statuses that the
scheduler could not place reports the scheduler's reason (`Unschedulable`).

### PrometheusClient

Four instant queries (`GET /api/v1/query`), run concurrently through one
`httpx.AsyncClient`, bounded by `PROMETHEUS_TIMEOUT_SECONDS`.

| Metric | PromQL |
|---|---|
| CPU usage (millicores) | `sum(rate(container_cpu_usage_seconds_total{namespace="<ns>",pod=~"<pods>",container!="",container!="POD"}[5m])) * 1000` |
| Memory usage (bytes) | `sum(container_memory_working_set_bytes{namespace="<ns>",pod=~"<pods>",container!="",container!="POD"})` |
| Memory limit (bytes) | `sum(kube_pod_container_resource_limits{namespace="<ns>",pod=~"<pods>",resource="memory"})` |
| Restart rate (/min) | `sum(increase(kube_pod_container_status_restarts_total{namespace="<ns>",pod=~"<pods>"}[5m])) / 5` |

`<pods>` is the exact list of the Deployment's pod names when they are known, otherwise
the naming scheme `<deployment>-[a-z0-9]+-[a-z0-9]+`. Names are checked with
`is_valid_object_name` first; a valid name contains only `[a-z0-9.-]`, so a query built
from it cannot close its string or add a matcher. For any other name no query is sent.

`get_metrics` returns `MetricsResult(metrics, warnings)` and never raises (except for
the namespace guard). A crash-looping container usually lives too briefly to have CPU
and memory samples; that is reported as "no data", not as a failure.

### Webhook

`require_webhook_token` is a route dependency, so it runs before the payload is parsed.
The token is compared with `secrets.compare_digest`.

An incident stores the alert occurrence in `fingerprint`:
`<fingerprint>@<startsAt>` when Alertmanager sends a start time, otherwise the bare
fingerprint. At creation the incident also gets a first `deployment_name` from the
target's name alone (`deployment_name_for`), which `collect_evidence` replaces with the
resolved owner. A firing alert is a duplicate when

1. an open incident exists for the same namespace and Deployment (or the same target), or
2. an incident with the same occurrence exists that is not `failed`. Without a start
   time only open incidents count, because a repeat cannot be told from a new firing.

## Data Models

### PodInfo

```python
@dataclass(frozen=True)
class PodInfo:
    name: str
    namespace: str
    phase: str                    # Pending | Running | Succeeded | Failed | Unknown
    restart_count: int
    image: str
    node: str
    labels: dict[str, str]
    last_termination_reason: str | None
    container: str                # the container these fields describe
    ready: bool
    state: str                    # running | waiting | terminated | unknown
    waiting_reason: str | None    # e.g. CrashLoopBackOff, ImagePullBackOff
    waiting_message: str | None
    last_exit_code: int | None
    owner_kind: str | None        # e.g. ReplicaSet
    owner_name: str | None

    status   -> str               # waiting reason, else termination reason, else phase
    troubled -> bool
```

### DeploymentInfo, ContainerSpec, ReplicaSetInfo

```python
@dataclass(frozen=True)
class ContainerSpec:
    name: str
    image: str
    memory_limit: str | None      # Kubernetes quantity, e.g. "64Mi"
    memory_request: str | None
    cpu_limit: str | None
    cpu_request: str | None

@dataclass(frozen=True)
class DeploymentInfo:
    name: str
    namespace: str
    revision: int
    replicas: int
    ready_replicas: int
    updated_replicas: int
    containers: tuple[ContainerSpec, ...]
    labels: dict[str, str]

@dataclass(frozen=True)
class ReplicaSetInfo:
    name: str
    namespace: str
    revision: int
    owner_deployment: str | None
    images: tuple[str, ...]
    replicas: int
    ready_replicas: int
```

### WorkloadMetrics and MetricsResult

```python
@dataclass(frozen=True)
class WorkloadMetrics:            # None means "no data"
    cpu_usage_millicores: float | None
    memory_usage_bytes: float | None
    memory_limit_bytes: float | None
    restart_rate_per_minute: float | None

@dataclass(frozen=True)
class MetricsResult:
    metrics: WorkloadMetrics | None
    warnings: tuple[str, ...]
```

### Evidence (API model, camelCase on the wire)

```python
class PodEvidence(CamelModel):
    name, namespace, phase, status, restart_count, image, node, container, ready,
    waiting_reason, waiting_message, last_termination_reason, last_exit_code, labels

class DeploymentEvidence(CamelModel):
    name, revision, replicas, ready_replicas, updated_replicas
    containers: list[ContainerEvidence]      # name, image, memory/cpu limit and request
    revisions: list[RevisionEvidence]        # revision, replica_set, images, replicas,
                                             # ready_replicas; newest first, at most 5

class MetricsEvidence(CamelModel):
    cpu_usage_millicores, memory_usage_bytes, memory_limit_bytes, restart_rate_per_minute

class Evidence(CamelModel):
    pod: PodEvidence | None
    deployment: DeploymentEvidence | None
    logs: str                                # last 200 lines / 16,000 chars, redacted
    log_source: "current" | "previous" | "none"
    events: list[EventEvidence]              # oldest first, at most 20
    metrics: MetricsEvidence | None
    warnings: list[str]
```

Evidence stored by Phase 1 still loads: the new fields have defaults, and
`pod_status()` falls back to `phase` when `status` is empty. The database schema does
not change.

### AgentState

`collect_evidence` adds `deployment_missing: bool`: true when the cluster was asked and
has no Deployment with the resolved name. `propose_fix` then proposes nothing.

### Settings

| Setting | Type | Default | Rule |
|---|---|---|---|
| `KUBERNETES_MODE` | str | `fake` | `fake` or `real` |
| `KUBERNETES_CONTEXT` | str | empty | kubeconfig context; empty means the current one |
| `KUBERNETES_TIMEOUT_SECONDS` | int | `10` | 1 to 120 |
| `PROMETHEUS_TIMEOUT_SECONDS` | int | `10` | 1 to 120 |
| `PROMETHEUS_URL` | str | `http://localhost:9090` | must start with `http://` or `https://` |
| `WEBHOOK_TOKEN` | SecretStr | empty | empty means no authentication |

## Correctness Properties

Each property is checked by a Hypothesis test that generates the inputs.

### Property 1: Redaction never lets a secret through

For any secret value given to a key that names a secret, and for any secret inside an
authorization header, a URL, a command-line flag or a known token shape, placed anywhere
in a log, the redacted text is the same whatever the secret was. A text that does not
depend on the secret cannot contain it, in whole or in part. (The tests are stated this
way because "the secret is not in the output" fails for the wrong reason when a
generated secret happens to occur in the text that is kept, such as a header name.)
Redacting twice equals redacting once, for any text.

Tests: `test_any_secret_after_a_secret_key_is_removed`,
`test_any_secret_in_a_known_form_is_removed`, `test_redaction_is_idempotent`
(`tests/test_redaction.py`).

**Validates: Requirements 5.3, 5.4**

### Property 2: An unwatched namespace never reaches the cluster

For any namespace string outside `WATCHED_NAMESPACES`, every read method of both
Kubernetes client implementations raises `NamespaceNotWatchedError`, and the real client
makes no API call.

Tests: `test_any_unwatched_namespace_refused_reads` (`tests/test_kubernetes.py`),
`test_any_unwatched_namespace_is_refused_before_any_api_call`
(`tests/test_kubernetes_real.py`).

**Validates: Requirements 1.5, 4.9**

### Property 3: Failing reads become warnings, not failures

For any combination of optional reads that fail (ReplicaSets, Deployment, log, events),
with a timeout or an API error, `collect_evidence` returns evidence that names the
resolved Deployment and the pod, carries at least one warning per failed read, and does
not raise.

Test: `test_any_combination_of_failing_optional_reads_still_yields_evidence`
(`tests/test_collect_evidence.py`).

**Validates: Requirements 8.5, 5.6**

### Property 4: Only valid names reach a Prometheus query

For any deployment name, namespace and pod names, a query is built only when the
namespace and at least one name are valid Kubernetes object names, and the pod
expression of every query contains nothing outside `[a-z0-9.-]` and the fixed regular
expression characters.

Test: `test_only_valid_names_ever_reach_a_query` (`tests/test_prometheus.py`).

**Validates: Requirements 4.5**

## Error Handling

| Error | Source | Handling |
|---|---|---|
| `NamespaceNotWatchedError` | any client method | Always stops the run; the incident fails. Never downgraded to a warning |
| `KubernetesConfigError` | `RealKubernetesClient` constructor at startup | The application does not start; the message says which context was tried |
| `KubernetesTimeoutError`, `KubernetesApiError` on `list_pods` | real client | The run fails with the error; the report says no fix was applied |
| The same on any other read | real client | A warning in the evidence; the investigation continues |
| `PreviousLogsUnavailableError` | `get_pod_logs_previous` | The current log is used; a warning says so |
| Log read answers 404 and no pod was found | real client | No extra warning; "no pod was found" already says it |
| Unexpected exception in an optional read | mapping code | Logged with its stack; a warning in the evidence |
| Prometheus unreachable, timeout, HTTP error, malformed answer | `PrometheusClient` | No metrics, one warning; never raises |
| One Prometheus query empty or failed | `PrometheusClient` | That metric is `None`; a warning names it |
| Missing or wrong bearer token | webhook | HTTP 401 with `WWW-Authenticate: Bearer`; nothing is created |
| Target is not a valid object name | webhook | The alert is skipped |
| No Deployment for the target | `collect_evidence` | Warning; `deployment_missing`; no fix proposed; incident ends `failed` |

A run that failed does not block the next repeat of the same alert: Alertmanager's
reminder starts a fresh investigation.

## Testing Strategy

All async tests use `@pytest.mark.anyio`. No test opens a network connection and none
needs a cluster; `KUBERNETES_MODE=fake` is the default, so CI needs nothing extra.

| Test file | What it covers |
|---|---|
| `tests/test_kubernetes.py` | Interface through the fake: reads, guards, write stubs, namespace property |
| `tests/test_kubernetes_fake.py` | Fake data shaped like a real cluster; resolver; pods of a Deployment; names; quantities |
| `tests/test_kubernetes_real.py` | Real client against `tests/kube_fixtures.py`: mapping, logs, events, timeouts, errors, credentials |
| `tests/kube_fixtures.py` | The recorded cluster: official model objects copied from the kind cluster, and stand-ins for `CoreV1Api` / `AppsV1Api` |
| `tests/test_prometheus.py` | Queries, parsing, every failure mode, untrusted names; `httpx.MockTransport` |
| `tests/test_redaction.py` | Each kind of secret, what is left alone, the redaction properties |
| `tests/test_evidence.py` | Truncation, redaction order, Deployment and metrics evidence, pod choice, rules on real-shaped pods |
| `tests/test_collect_evidence.py` | The node: fake victims, log choice, failure policy, missing Deployment, clients |
| `tests/test_webhook.py` | Bearer token, one incident per problem, untrusted names, application clients |
| `tests/test_clients.py` | Which clients `KUBERNETES_MODE` selects |
| `tests/test_phase2_integration.py` | Whole application in real mode over the recorded cluster: the three victims, partial failures, startup |

The recorded cluster keeps the tests honest about real data: a crash-looping pod is
`Running`, an OOM kill leaves no pod event, an image-pull back-off is a Normal event.

The exit criteria are checked on the kind cluster itself, by hand, with
`make dev-cluster` (see tasks.md).
