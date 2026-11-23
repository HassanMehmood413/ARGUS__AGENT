/**
 * The graveyard (`GET /api/v1/apps`): one grave per Deployment of each watched
 * namespace, decided by the backend (`app/graveyard.py`, spec phase-5-haunted-ui
 * R1). Mirrors `AppsResponse` in backend/app/api/schemas.py.
 */

import type { IncidentStatus, Risk, Severity } from "./incident";

export type GraveState =
  /** Calm. */
  | "healthy"
  | "resolved"
  | "starting"
  /** Argus is working on it. */
  | "investigating"
  | "fixing"
  | "verifying"
  /** A fix waits for a person's yes or no. */
  | "awaiting_approval"
  /** Broken. */
  | "needs_human"
  | "crash_loop"
  | "out_of_memory"
  | "bad_release"
  | "not_responding"
  | "unhealthy";

/** The app's latest incident, as the grave links to it. */
export interface AppIncident {
  id: string;
  status: IncidentStatus;
  severity: Severity;
  proposedAction: string | null;
  risk: Risk | null;
  createdAt: string;
  updatedAt: string;
}

export interface AppGrave {
  name: string;
  namespace: string;
  state: GraveState;
  /** One line: what is wrong, or what Argus wants to do. */
  detail: string;
  /** How thick the fog is; null for a calm grave. */
  severity: Severity | null;
  replicas: number;
  readyReplicas: number;
  restarts: number;
  /** Labelled `argus.dev/victim: "true"`: the only apps chaos may touch. */
  victim: boolean;
  incident: AppIncident | null;
}

/** A watched namespace whose apps could not be read, with what to do about it. */
export interface NamespaceProblem {
  namespace: string;
  message: string;
}

export interface AppsResponse {
  apps: AppGrave[];
  problems: NamespaceProblem[];
  checkedAt: string;
}
