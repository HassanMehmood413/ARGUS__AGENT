/**
 * Types of the backend API.
 *
 * They mirror "Incident JSON" in .kiro/specs/foundation/design.md. Responses
 * are camelCase; `parameters` and event `payload` are passed through by the
 * backend unchanged, so their keys are snake_case.
 */

export type IncidentStatus =
  | "pending"
  | "investigating"
  | "awaiting_approval"
  | "resolved"
  | "rejected"
  | "failed";

export type Severity = "low" | "medium" | "high" | "critical";

export type Risk = "low" | "medium" | "high";

export type Scenario = "crash_loop" | "oom" | "bad_release";

export type DiagnosisCategory = "crash_loop" | "oom" | "bad_release" | "healthy" | "unknown";

export interface PodEvidence {
  name: string;
  namespace: string;
  phase: string;
  restartCount: number;
  image: string;
  node: string;
  lastTerminationReason: string | null;
  labels: Record<string, string>;
}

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
  logs: string;
  events: EventEvidence[];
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
}

export interface Incident {
  id: string;
  podName: string;
  namespace: string;
  deploymentName: string | null;
  source: "alertmanager" | "manual";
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
  createdAt: string;
  updatedAt: string;
}

export type AgentEventType =
  | "node_entered"
  | "analysis_complete"
  | "fix_proposed"
  | "awaiting_approval"
  | "fix_applied"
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
  watchedNamespaces: string[];
}
