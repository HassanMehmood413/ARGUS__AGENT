import type { Diagnosis, Evidence, Incident, IncidentEvent } from "../types/incident";

/** memory-zombie as a real cluster reports it: phase Running, container waiting. */
export const oomEvidence: Evidence = {
  pod: {
    name: "memory-zombie-6b474476c4-m7xqz",
    namespace: "crypt",
    phase: "Running",
    status: "CrashLoopBackOff",
    restartCount: 7,
    image: "memory-zombie:1.0",
    node: "argus-control-plane",
    container: "app",
    ready: false,
    waitingReason: "CrashLoopBackOff",
    waitingMessage: "back-off 5m0s restarting failed container=app",
    lastTerminationReason: "OOMKilled",
    lastExitCode: 137,
    labels: { app: "memory-zombie" },
  },
  deployment: {
    name: "memory-zombie",
    revision: 1,
    replicas: 1,
    readyReplicas: 0,
    updatedReplicas: 1,
    containers: [
      {
        name: "app",
        image: "memory-zombie:1.0",
        memoryLimit: "64Mi",
        memoryRequest: "32Mi",
        cpuLimit: null,
        cpuRequest: "10m",
      },
    ],
    revisions: [
      {
        revision: 1,
        replicaSet: "memory-zombie-6b474476c4",
        images: ["memory-zombie:1.0"],
        replicas: 1,
        readyReplicas: 0,
      },
    ],
  },
  logs: "Loading catalogue into memory (127Mi)",
  logSource: "current",
  metrics: {
    cpuUsageMillicores: 38,
    memoryUsageBytes: 61 * 1024 * 1024,
    memoryLimitBytes: 64 * 1024 * 1024,
    restartRatePerMinute: 0.2,
  },
  events: [
    {
      reason: "OOMKilling",
      message: "Memory cgroup out of memory: Killed process 4242 (app)",
      count: 7,
      type: "Warning",
      firstTime: "2026-10-31T00:00:00+00:00",
      lastTime: "2026-10-31T00:05:00+00:00",
    },
  ],
  warnings: [],
};

export const oomDiagnosis: Diagnosis = {
  rootCause: "memory-zombie is killed by the kernel for exceeding its memory limit.",
  category: "oom",
  confidence: 1,
  reasoning: "The container's last termination reason is OOMKilled.",
  evidenceRefs: ["last termination reason: OOMKilled", "event OOMKilling x7"],
  proposedActions: [
    {
      type: "set_memory_limit",
      parameters: { container: "app", memory_limit: "128Mi" },
      reason: "Raises the memory limit from 64Mi to 128Mi so the container is no longer killed.",
    },
  ],
  escalate: false,
  escalationReason: "",
  guardrailNotes: [],
  source: "rules",
  model: null,
  promptVersion: null,
};

export function makeIncident(overrides: Partial<Incident> = {}): Incident {
  return {
    id: "inc-1",
    podName: "memory-zombie",
    namespace: "crypt",
    deploymentName: "memory-zombie",
    source: "manual",
    status: "awaiting_approval",
    severity: "high",
    proposedAction: "set_memory_limit",
    risk: "medium",
    confidence: 1,
    decision: null,
    decisionReason: null,
    report: null,
    evidence: oomEvidence,
    diagnosis: oomDiagnosis,
    createdAt: "2026-11-22T08:00:00Z",
    updatedAt: "2026-11-22T08:00:04Z",
    ...overrides,
  };
}

export function makeEvent(overrides: Partial<IncidentEvent> = {}): IncidentEvent {
  return {
    id: 1,
    incidentId: "inc-1",
    type: "node_entered",
    payload: { node: "start" },
    createdAt: "2026-11-22T08:00:00Z",
    ...overrides,
  };
}
