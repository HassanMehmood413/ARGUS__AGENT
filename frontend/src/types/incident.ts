/**
 * Types of the backend API.
 *
 * They mirror "Incident JSON" in .kiro/specs/foundation/design.md and the
 * evidence model in .kiro/specs/phase-2-monitoring/design.md. Responses are
 * camelCase; `parameters` and event `payload` are passed through by the
 * backend unchanged, so their keys are snake_case.
 */

export type IncidentStatus =
  | "pending"
  | "investigating"
  | "awaiting_approval"
  /** The fix is being applied. */
  | "fixing"
  /** The fix was applied; Argus is watching the app recover. */
  | "verifying"
  | "resolved"
  | "rejected"
  /** Argus did not act: no safe fix is known. A human has to look at it. */
  | "escalated"
  /** The run itself broke, or the cluster rejected a fix. */
  | "failed";

export type Severity = "low" | "medium" | "high" | "critical";

/** Who reported the problem: Alertmanager, someone by hand, or Argus watching the cluster itself. */
export type IncidentSource = "alertmanager" | "manual" | "watcher";

export type Risk = "low" | "medium" | "high";

export type Scenario = "crash_loop" | "oom" | "bad_release" | "not_responding";

export type DiagnosisCategory =
  | "crash_loop"
  | "oom"
  | "bad_release"
  | "not_responding"
  | "cpu_saturation"
  | "healthy"
  | "unknown";

export interface PodEvidence {
  name: string;
  namespace: string;
  /** Kubernetes pod phase. A crash-looping pod is "Running". */
  phase: string;
  /**
   * The pod in one word, as `kubectl get pods` shows it ("CrashLoopBackOff").
   * Empty on incidents stored before this field existed; use `phase` then.
   */
  status: string;
  restartCount: number;
  image: string;
  node: string;
  container: string;
  ready: boolean;
  waitingReason: string | null;
  waitingMessage: string | null;
  lastTerminationReason: string | null;
  lastExitCode: number | null;
  labels: Record<string, string>;
}

export interface ContainerEvidence {
  name: string;
  image: string;
  memoryLimit: string | null;
  memoryRequest: string | null;
  cpuLimit: string | null;
  cpuRequest: string | null;
}

/** One revision of a Deployment (a ReplicaSet). */
export interface RevisionEvidence {
  revision: number;
  replicaSet: string;
  images: string[];
  replicas: number;
  readyReplicas: number;
}

export interface DeploymentEvidence {
  name: string;
  revision: number;
  replicas: number;
  readyReplicas: number;
  updatedReplicas: number;
  containers: ContainerEvidence[];
  /** Revision history, newest first. */
  revisions: RevisionEvidence[];
}

/** Prometheus metrics summed over the Deployment's pods. null means no data. */
export interface MetricsEvidence {
  cpuUsageMillicores: number | null;
  memoryUsageBytes: number | null;
  memoryLimitBytes: number | null;
  restartRatePerMinute: number | null;
}

export type LogSource = "current" | "previous" | "none";

export interface EventEvidence {
  reason: string;
  message: string;
  count: number;
  type: string;
  firstTime: string;
  lastTime: string;
}

export interface Evidence {
  pod: PodEvidence | null;
  deployment: DeploymentEvidence | null;
  logs: string;
  /** Which container run `logs` is from: the current one, or the one that crashed. */
  logSource: LogSource;
  events: EventEvidence[];
  metrics: MetricsEvidence | null;
  warnings: string[];
}

export interface ProposedFix {
  type: string;
  parameters: Record<string, unknown>;
  reason: string;
}

export interface Diagnosis {
  rootCause: string;
  category: DiagnosisCategory;
  confidence: number;
  reasoning: string;
  evidenceRefs: string[];
  proposedActions: ProposedFix[];
  /** True when Argus must not act and a human has to look at the incident. */
  escalate: boolean;
  /** Why Argus did not act. Empty when it acted. */
  escalationReason: string;
  /** What the guardrails dropped or changed in the diagnosis, and why. */
  guardrailNotes: string[];
  /** Who diagnosed: the LLM, the built-in rules, or the rules because the LLM failed. */
  source: "llm" | "rules" | "fallback";
  /** The LLM model that answered; null for the rules. */
  model: string | null;
  /** The prompt template the LLM was asked with; null for the rules. */
  promptVersion: string | null;
}

/** The Deployment at one moment: read just before a fix, or answered by the write. */
export interface DeploymentSnapshot {
  name: string;
  namespace: string;
  revision: number;
  generation: number;
  observedGeneration: number;
  replicas: number;
  readyReplicas: number;
  updatedReplicas: number;
  availableReplicas: number;
  restartedAt: string | null;
  containers: ContainerEvidence[];
}

/** One field a fix changed, in words: "container app memory limit", 64Mi → 128Mi. */
export interface FieldChange {
  field: string;
  before: string | null;
  after: string | null;
}

export type ActionStatus = "dry_run" | "applied" | "refused" | "failed" | "uncertain";

/** One action of a fix, as it was run. */
export interface ActionRecord {
  name: string;
  params: Record<string, unknown>;
  status: ActionStatus;
  /** One sentence: what was done, or why nothing was. */
  message: string;
  before: DeploymentSnapshot | null;
  after: DeploymentSnapshot | null;
  changes: FieldChange[];
  startedAt: string;
  finishedAt: string;
}

/** What Argus saw while it watched the app after an applied fix. */
export interface Verification {
  outcome: "healthy" | "not_recovered";
  seconds: number;
  /** What the last look saw, in words. */
  detail: string;
}

/**
 * Why a fix that could run by itself waits for a human: the cooldown (the
 * Deployment was fixed a short while ago; the other fields say when and by
 * which incident), or no pod could be seen for the alert.
 */
export interface HeldBack {
  reason: "cooldown" | "pod_not_found";
  /** The reason in one sentence, as the report gives it. */
  note: string;
  fixedAt: string | null;
  incidentId: string | null;
  action: string | null;
  until: string | null;
  minutes: number | null;
}

export interface Incident {
  id: string;
  podName: string;
  namespace: string;
  deploymentName: string | null;
  source: IncidentSource;
  status: IncidentStatus;
  severity: Severity;
  proposedAction: string | null;
  risk: Risk | null;
  confidence: number | null;
  decision: "approved" | "rejected" | null;
  decisionReason: string | null;
  report: string | null;
  evidence: Evidence | null;
  diagnosis: Diagnosis | null;
  /** What the fix did, one record per action. Empty until a fix ran. */
  actions: ActionRecord[];
  verification: Verification | null;
  /** Why the fix waits for a human although it could run by itself. */
  heldBack: HeldBack | null;
  /** The name the approver gave. A record, not an authentication. */
  decidedBy: string | null;
  decidedAt: string | null;
  createdAt: string;
  updatedAt: string;
}

export type AgentEventType =
  | "node_entered"
  | "llm_called"
  | "analysis_complete"
  | "fix_proposed"
  | "awaiting_approval"
  | "decision_recorded"
  | "fix_started"
  | "action_finished"
  | "fix_applied"
  | "verification_started"
  | "verification_finished"
  | "notification_sent"
  | "notification_failed"
  | "escalated"
  | "report_written"
  | "error";

/** One message from the SSE stream (`GET /api/v1/stream`). */
export interface AgentEvent {
  type: AgentEventType;
  incident_id: string;
  payload: Record<string, unknown>;
}

/** One stored event (`GET /api/v1/incidents/{id}/events`). */
export interface IncidentEvent {
  id: number;
  incidentId: string;
  type: AgentEventType;
  payload: Record<string, unknown>;
  createdAt: string;
}

export interface Health {
  status: "ok";
  version: string;
  dryRun: boolean;
  llmProvider: string;
  /** The model that diagnoses incidents; null when the built-in rules do. */
  llmModel: string | null;
  /** "fake": built-in demo data. "real": a cluster is being read. */
  kubernetesMode: "fake" | "real";
  watchedNamespaces: string[];
  /** True when decisions and manual investigations need the access code. */
  accessCodeRequired: boolean;
  /** True on the public demo. */
  demoMode: boolean;
  /** Below this confidence (0 to 1) Argus never fixes anything by itself. */
  confidenceThreshold: number;
  /** Today's LLM_DAILY_TOKEN_BUDGET is used up: the rules diagnose until midnight UTC. */
  llmBudgetReached: boolean;
}
