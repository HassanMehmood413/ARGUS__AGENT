# Design Document

## Overview

Phase 2 replaces the monolithic `KubernetesClient` class with an interface and two
implementations, adds a `PrometheusClient`, extends the `Evidence` model with metrics
and a 200-line log limit, adds secret redaction, and wires everything into the
`collect_evidence` node. On the cluster side it ships `PrometheusRule` alerting rules
and an Alertmanager routing snippet. By the end of the phase, breaking a victim app
triggers an alert that creates a real incident with real evidence within about 5 minutes.

The LLM stays FakeLLM and DRY_RUN stays true throughout.

## Architecture

### Client interface split

```
app/integrations/kubernetes.py
  ├── KubernetesClientBase  (ABC)          ← new: shared interface
  ├── FakeKubernetesClient                 ← renamed from KubernetesClient
  └── RealKubernetesClient                 ← new

app/integrations/prometheus.py             ← new module
  └── PrometheusClient

app/integrations/clients.py               ← new: factory helpers
  ├── get_kubernetes_client(settings)
  └── get_prometheus_client(settings)
```

All existing code that referenced `KubernetesClient` will be updated to reference
`KubernetesClientBase`; the runtime instance is always obtained from the factory.
`get_kubernetes_client` reads `settings.kubernetes_mode` and returns either
`FakeKubernetesClient` or `RealKubernetesClient`.

### Evidence model extension

```
Evidence (existing, extended)
  pod: PodEvidence | None          ← unchanged
  logs: str                        ← truncated to last 200 lines, secrets redacted
  events: list[EventEvidence]      ← unchanged
  metrics: PrometheusMetrics | None   ← new
  warnings: list[str]              ← unchanged (now also carries prometheus warnings)
```

```
PrometheusMetrics (new CamelModel)
  cpu_usage_millicores: float | None
  memory_usage_bytes: float | None
  memory_limit_bytes: float | None
  restart_rate_per_minute: float | None
```

`PodEvidence.waiting_reason` is added alongside `last_termination_reason` so the
pattern detector can inspect the container's current waiting reason (e.g.
`CrashLoopBackOff`) when the pod phase is `Running`.

### PodInfo extension

`PodInfo` gains a `waiting_reason: str | None` field. `RealKubernetesClient` populates
it from `container_statuses[0].state.waiting.reason`. `FakeKubernetesClient` sets it
for the `crash-wraith` victim to preserve test coverage. The pattern detector
`_crash_loop_signals` is updated to check `pod.waiting_reason == "CrashLoopBackOff"` in
addition to `pod.phase == "CrashLoopBackOff"`.

## Components and Interfaces

| Component | File | Responsibility |
|---|---|---|
| `KubernetesClientBase` | `app/integrations/kubernetes.py` | Abstract interface for all Kubernetes reads and write stubs |
| `FakeKubernetesClient` | `app/integrations/kubernetes.py` | Returns canned Phase 1 data; used when `KUBERNETES_MODE=fake` |
| `RealKubernetesClient` | `app/integrations/kubernetes.py` | Calls the real Kubernetes API; used when `KUBERNETES_MODE=real` |
| `PrometheusClient` | `app/integrations/prometheus.py` | Queries Prometheus for CPU, memory, and restart metrics |
| `redact_secrets` | `app/integrations/redaction.py` | Removes secrets from log text before storage |
| `get_kubernetes_client` | `app/integrations/clients.py` | Factory: returns the right KubernetesClient for the current settings |
| `get_prometheus_client` | `app/integrations/clients.py` | Factory: constructs a PrometheusClient from settings |
| `resolve_deployment` | `app/integrations/kubernetes.py` | Walks pod → ReplicaSet → Deployment via ownerReferences |
| `build_evidence` (extended) | `app/agents/evidence.py` | Assembles Evidence from pod, logs, events, metrics, and warnings |
| `collect_evidence` (updated) | `app/agents/nodes/collect_evidence.py` | Node that calls the clients and stores Evidence on the incident |
| `PrometheusRule` manifest | `cluster/monitoring/argus-alert-rules.yaml` | Defines four alerting rules for the `crypt` namespace |
| Alertmanager routing | `cluster/monitoring/alertmanager-config-patch.yaml` | Routes `crypt` alerts to the Argus webhook |

## Data Models

### PodInfo (extended)

```python
@dataclass(frozen=True)
class PodInfo:
    name: str
    namespace: str
    phase: str
    restart_count: int
    image: str
    node: str
    last_termination_reason: str | None
    waiting_reason: str | None      # NEW: e.g. "CrashLoopBackOff", "ImagePullBackOff"
    labels: dict[str, str]
```

### PodEvidence (extended)

```python
class PodEvidence(CamelModel):
    name: str
    namespace: str
    phase: str
    restart_count: int
    image: str
    node: str
    last_termination_reason: str | None = None
    waiting_reason: str | None = None   # NEW
    labels: dict[str, str] = {}
```

### PrometheusMetrics (new)

```python
class PrometheusMetrics(CamelModel):
    cpu_usage_millicores: float | None = None
    memory_usage_bytes: float | None = None
    memory_limit_bytes: float | None = None
    restart_rate_per_minute: float | None = None
```

### Evidence (extended)

```python
class Evidence(CamelModel):
    pod: PodEvidence | None = None
    logs: str = ""                        # max 200 lines, secrets redacted
    events: list[EventEvidence] = []
    metrics: PrometheusMetrics | None = None   # NEW
    warnings: list[str] = []
```

### DeploymentInfo (new)

```python
@dataclass(frozen=True)
class DeploymentInfo:
    name: str
    namespace: str
    revision: int
    labels: dict[str, str]
```

### ReplicaSetInfo (new)

```python
@dataclass(frozen=True)
class ReplicaSetInfo:
    name: str
    namespace: str
    revision: int
    owner_deployment: str
```

## Error Handling

| Error | Source | Handling |
|---|---|---|
| `KubernetesTimeoutError` | RealKubernetesClient (any call) | Evidence builder records a warning; incident continues with partial evidence |
| `KubernetesConfigError` | RealKubernetesClient constructor | App startup fails with a clear message; operator must check cluster credentials |
| `PreviousLogsUnavailableError` | `get_pod_logs_previous` | Evidence builder falls back to current log and records a warning |
| `NamespaceNotWatchedError` | Any client method | Propagates to `collect_evidence`; incident fails (namespace guard violation) |
| Prometheus unreachable | PrometheusClient | `metrics=None` for all fields; single warning added to evidence; incident continues |
| Prometheus query returns empty | PrometheusClient | Affected metric set to `None`; warning added for that metric |
| Missing bearer token (webhook) | Webhook handler | Returns HTTP 401 immediately; Alertmanager retries according to its own backoff |

## Testing Strategy

All tests use `@pytest.mark.anyio` for async tests. No test makes a real network call.

- `FakeKubernetesClient` is used directly in all graph and node tests.
- `RealKubernetesClient` is tested against a mock of `kubernetes.client.CoreV1Api` and
  `kubernetes.client.AppsV1Api` injected at construction time.
- `PrometheusClient` tests use `httpx.MockTransport` or `respx` fixtures.
- The Hypothesis property test generates log strings with embedded secrets and asserts
  that `redact_secrets` removes all of them.
- The `collect_evidence` integration test runs the node with both `KUBERNETES_MODE=fake`
  (no behavior change from Phase 1) and with stub real clients to verify the new
  Prometheus and previous-log paths.

## Module designs

### KubernetesClientBase (ABC)

```python
class KubernetesClientBase(ABC):
    @abstractmethod
    async def list_pods(self, namespace: str) -> list[PodInfo]: ...
    @abstractmethod
    async def get_pod_logs(
        self, pod_name: str, namespace: str, tail_lines: int = 200
    ) -> str: ...
    @abstractmethod
    async def get_pod_logs_previous(
        self, pod_name: str, namespace: str, tail_lines: int = 200
    ) -> str:
        """Return previous container logs, or raise PreviousLogsUnavailableError."""
        ...
    @abstractmethod
    async def get_events(
        self,
        namespace: str,
        field_selector: str | None = None,
        pod_name: str | None = None,
    ) -> list[PodEvent]: ...
    @abstractmethod
    async def get_deployment(
        self, deployment_name: str, namespace: str
    ) -> DeploymentInfo: ...
    @abstractmethod
    async def get_replicasets(
        self, namespace: str, deployment_name: str
    ) -> list[ReplicaSetInfo]: ...
    # write stubs (unchanged signatures from Phase 1)
    @abstractmethod
    async def restart_deployment(self, ...) -> dict[str, Any]: ...
    @abstractmethod
    async def rollback_deployment(self, ...) -> dict[str, Any]: ...
    @abstractmethod
    async def scale_deployment(self, ...) -> dict[str, Any]: ...
    @abstractmethod
    async def set_memory_limit(self, ...) -> dict[str, Any]: ...
```

New data classes added to `kubernetes.py`:

```python
@dataclass(frozen=True)
class DeploymentInfo:
    name: str
    namespace: str
    revision: int
    labels: dict[str, str]

@dataclass(frozen=True)
class ReplicaSetInfo:
    name: str
    namespace: str
    revision: int
    owner_deployment: str
```

### RealKubernetesClient

Uses the official `kubernetes` Python client (already in `pyproject.toml`). All calls
are wrapped in `asyncio.to_thread` because the official client is synchronous. Each
wrapped call is given a `timeout` equal to `settings.kubernetes_timeout_seconds`.

Credential loading order:
1. `config.load_incluster_config()` — succeeds inside a pod with a mounted service account.
2. `config.load_kube_config()` — succeeds on a developer machine with a kubeconfig file.

Both are tried at construction time; a failure in both raises `KubernetesConfigError`
with a clear message.

**Timeout wrapping pattern:**

```python
async def _call(self, fn: Callable[[], T]) -> T:
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(fn),
            timeout=self._timeout,
        )
    except TimeoutError as exc:
        raise KubernetesTimeoutError(str(exc)) from exc
```

**Previous log fallback:**

```python
async def get_pod_logs_previous(
    self, pod_name: str, namespace: str, tail_lines: int = 200
) -> str:
    self._check_namespace(namespace)
    try:
        return await self._call(
            lambda: self._core.read_namespaced_pod_log(
                pod_name, namespace,
                tail_lines=tail_lines,
                previous=True,
            )
        )
    except ApiException as exc:
        raise PreviousLogsUnavailableError(pod_name) from exc
```

The evidence builder catches `PreviousLogsUnavailableError`, falls back to
`get_pod_logs`, and appends a warning.

**Container state mapping:**

```python
def _map_pod(self, pod: V1Pod) -> PodInfo:
    cs = (pod.status.container_statuses or [{}])[0]
    waiting_reason = None
    last_termination_reason = None
    if cs.state and cs.state.waiting:
        waiting_reason = cs.state.waiting.reason
    if cs.last_state and cs.last_state.terminated:
        last_termination_reason = cs.last_state.terminated.reason
    return PodInfo(
        name=pod.metadata.name,
        namespace=pod.metadata.namespace,
        phase=pod.status.phase or "Unknown",
        restart_count=cs.restart_count or 0,
        image=cs.image or "",
        node=pod.spec.node_name or "",
        last_termination_reason=last_termination_reason,
        waiting_reason=waiting_reason,
        labels=dict(pod.metadata.labels or {}),
    )
```

### Deployment resolver

The resolver lives in `app/integrations/kubernetes.py` as a standalone async function:

```python
async def resolve_deployment(
    pod_name: str,
    namespace: str,
    client: KubernetesClientBase,
) -> str:
```

Algorithm:
1. Call `client.list_pods(namespace)` and find the pod by name.
2. Walk `pod.metadata.owner_references` for a reference with `kind=ReplicaSet`.
3. Call `client.get_replicasets(namespace, ...)` and find the ReplicaSet.
4. Walk `replicaset.metadata.owner_references` for a reference with `kind=Deployment`.
5. Return the Deployment name.
6. If any step fails, fall back to the existing `deployment_name_for(pod_name, pods)`
   helper (label-based match).

`collect_evidence` calls `resolve_deployment` when `KUBERNETES_MODE=real`; for
`KUBERNETES_MODE=fake` it keeps calling `deployment_name_for` unchanged.

### PrometheusClient

New file `app/integrations/prometheus.py`. Uses `httpx.AsyncClient` for HTTP calls.

```python
class PrometheusClient:
    def __init__(self, settings: Settings) -> None:
        self._base_url = settings.prometheus_url
        self._timeout = settings.prometheus_timeout_seconds
        self._token = settings.webhook_token  # reuses same secret if set

    async def get_metrics(
        self, deployment_name: str, namespace: str
    ) -> PrometheusMetrics:
```

Queries run as individual PromQL instant queries via `GET /api/v1/query`. All four
queries are issued with `asyncio.gather`; a failed or empty query sets its metric to
`None` and appends a warning. If the entire Prometheus host is unreachable, all metrics
are `None` and a single "Prometheus unavailable" warning is added.

PromQL expressions used:

| Metric | PromQL |
|---|---|
| CPU usage (millicores) | `sum(rate(container_cpu_usage_seconds_total{namespace=~"<ns>",pod=~"<dep>-.*",container!=""}[5m])) * 1000` |
| Memory usage (bytes) | `sum(container_memory_working_set_bytes{namespace="<ns>",pod=~"<dep>-.*",container!=""})` |
| Memory limit (bytes) | `sum(kube_pod_container_resource_limits{namespace="<ns>",pod=~"<dep>-.*",resource="memory"})` |
| Restart rate (/min) | `sum(increase(kube_pod_container_status_restarts_total{namespace="<ns>",pod=~"<dep>-.*"}[5m])) / 5` |

The PrometheusClient never makes real HTTP calls in tests. Tests supply an
`httpx.MockTransport` or a recorded fixture.

### Evidence builder

Extends the existing `build_evidence` function in `app/agents/evidence.py`:

```python
def build_evidence(
    target: str,
    pod: PodInfo | None,
    logs: str,
    events: Sequence[PodEvent],
    metrics: PrometheusMetrics | None = None,
    extra_warnings: Sequence[str] = (),
) -> Evidence:
```

**Log truncation:** `_tail(logs, max_lines=200)` replaces `MAX_LOG_LINES = 50`.

**Secret redaction:** applied to `logs` immediately before truncation. The redaction
function `redact_secrets(text: str) -> str` lives in a new module
`app/integrations/redaction.py` and applies the following patterns in order:

| Pattern | Replacement |
|---|---|
| `Authorization: Bearer <token>` header | `Authorization: Bearer [REDACTED]` |
| `Authorization: Token <token>` header | `Authorization: Token [REDACTED]` |
| `password=<value>` or `password: <value>` (case-insensitive) | `password=[REDACTED]` |
| `token=<value>` or `token: <value>` (case-insensitive) | `token=[REDACTED]` |
| `api_key=<value>` or `apikey=<value>` (case-insensitive) | `api_key=[REDACTED]` |
| `sk-<32+ alphanumeric/dash/underscore chars>` (OpenAI key pattern) | `[REDACTED]` |

The property test (`test_redaction_property.py`) uses Hypothesis to generate log strings
that contain synthesized secrets and asserts that `redact_secrets` leaves none of them
in the output.

### collect_evidence node update

```python
async def collect_evidence(state: AgentState, settings: Settings) -> AgentState:
    k8s = get_kubernetes_client(settings)
    prom = get_prometheus_client(settings)
    # resolve deployment ...
    # fetch pod, logs, previous logs (with fallback), events ...
    # fetch prometheus metrics (with fallback) ...
    # call build_evidence(target, pod, logs, events, metrics, extra_warnings)
    # persist evidence to db ...
    return AgentState(deployment_name=..., evidence=...)
```

The node is not responsible for constructing clients; it receives them from the factory
helpers. The factory helpers read `settings` and are called once at the start of the
node. This satisfies the "one Settings object per run" rule.

### WEBHOOK_TOKEN authentication

The existing webhook handler in `app/api/webhooks.py` is extended:

```python
async def alertmanager_webhook(
    request: Request,
    settings: SettingsDep,
    ...
):
    if settings.webhook_token.get_secret_value():
        auth = request.headers.get("Authorization", "")
        if auth != f"Bearer {settings.webhook_token.get_secret_value()}":
            raise HTTPException(status_code=401, detail="Invalid or missing token")
```

The token value is never logged; it is accessed only via `get_secret_value()` inside the
comparison.

## Cluster configuration

### PrometheusRule (`cluster/monitoring/argus-alert-rules.yaml`)

A `PrometheusRule` CRD object in namespace `monitoring` (where the Prometheus Operator
watches). The rule group name is `argus-crypt-victims`. Four alert rules:

| Alert | Condition | Severity |
|---|---|---|
| `ArgusContainerCrashLoopBackOff` | `kube_pod_container_status_restarts_total` increase > 0 in 5m in `crypt` | `critical` |
| `ArgusContainerOOMKilled` | `kube_pod_container_status_last_terminated_reason{reason="OOMKilled"}` > 0 in `crypt` | `critical` |
| `ArgusContainerImagePullFailed` | `kube_pod_container_status_waiting_reason{reason=~"ImagePullBackOff\|ErrImagePull"}` > 0 in `crypt` | `warning` |
| `ArgusContainerMemoryNear90Pct` | `container_memory_working_set_bytes / kube_pod_container_resource_limits{resource="memory"}` > 0.9 in `crypt` | `warning` |

Each alert carries labels `namespace: crypt` and `severity: <level>`.

### Alertmanager routing (`cluster/monitoring/alertmanager-config-patch.yaml`)

A `receiver` named `argus-webhook` is added to the Alertmanager configuration, and a
`route` matching `namespace=crypt` sends matching alerts to it. The webhook URL is
`http://host.docker.internal:8000/api/v1/webhooks/alertmanager`. When `WEBHOOK_TOKEN`
is set, the receiver includes a `http_config.bearer_token` field.

The file is applied as a Helm values override (`--set-file` or via the existing
`prometheus-values.yaml`).

## Settings additions

```python
# In Settings class:
kubernetes_mode: str = "fake"       # "fake" | "real"
kubernetes_timeout_seconds: int = Field(default=10, ge=1, le=120)
prometheus_timeout_seconds: int = Field(default=10, ge=1, le=120)
webhook_token: SecretStr = SecretStr("")
```

Validators:
- `kubernetes_mode` must be one of `{"fake", "real"}`.
- `kubernetes_timeout_seconds` and `prometheus_timeout_seconds` are bounded by `ge=1, le=120`.

## Error types (new)

All in `app/integrations/kubernetes.py` or a companion `exceptions.py`:

| Exception | Raised by |
|---|---|
| `KubernetesTimeoutError` | RealKubernetesClient when a call exceeds the timeout |
| `KubernetesConfigError` | RealKubernetesClient constructor when credentials cannot be loaded |
| `PreviousLogsUnavailableError` | RealKubernetesClient.get_pod_logs_previous |

## Test strategy

| Test file | What it covers |
|---|---|
| `tests/test_kubernetes_client.py` | FakeKubernetesClient unchanged; RealKubernetesClient via a mock of the official client |
| `tests/test_deployment_resolver.py` | Pod → RS → Deployment walk; fallback path |
| `tests/test_prometheus_client.py` | Metrics query; Prometheus-down fallback; timeout; no real HTTP |
| `tests/test_redaction_property.py` | Hypothesis property: redaction never leaks a generated secret |
| `tests/test_evidence_builder.py` | 200-line truncation; warnings for missing pod, previous log, Prometheus |
| `tests/test_webhook_token.py` | 401 when token set and missing; 200 when correct; 200 when unset |
| `tests/test_collect_evidence_node.py` | Node integration with fake clients in both modes |

No test makes a real network call.

## Correctness properties

- **P1 (redaction completeness):** For any log string containing a secret generated by
  the Hypothesis strategy `secret_strategy`, `redact_secrets(log_with_secret)` does not
  contain that secret.
- **P2 (namespace guard):** For any namespace string not in `watched_namespaces`, every
  read method on both KubernetesClient implementations raises `NamespaceNotWatchedError`.
- **P3 (evidence warnings on partial failure):** When any single client call raises an
  expected error, `build_evidence` returns an `Evidence` object with at least one
  warning and does not raise.
