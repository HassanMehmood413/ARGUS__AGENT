/**
 * Typed wrappers around the backend API.
 *
 * Every call goes to the dashboard's own origin; in development Vite proxies
 * `/api` to the backend (see vite.config.ts).
 */

import type { AppsResponse } from "../types/apps";
import type { ChaosDone, ChaosList } from "../types/chaos";
import type { AgentEvent, Health, Incident, IncidentEvent, Scenario } from "../types/incident";
import type { Components } from "../types/status";

const API = "/api/v1";

/** A response that was not 2xx. `status` is the HTTP status code. */
export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function errorMessage(response: Response): Promise<string> {
  try {
    const body: unknown = await response.json();
    if (body && typeof body === "object" && "detail" in body) {
      const detail = (body as { detail: unknown }).detail;
      return typeof detail === "string" ? detail : JSON.stringify(detail);
    }
  } catch {
    // Not JSON; fall through to the status text.
  }
  return response.statusText || `HTTP ${response.status}`;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API}${path}`, {
    ...init,
    headers: { Accept: "application/json", ...init?.headers },
  });
  if (!response.ok) {
    throw new ApiError(response.status, await errorMessage(response));
  }
  return (await response.json()) as T;
}

const ACCESS_CODE_KEY = "argus.accessCode";

/**
 * The access code, kept for this browser session only. Storage can be
 * unavailable (a private window, blocked site data); then the code simply
 * has to be entered again.
 */
export function getAccessCode(): string | null {
  try {
    return window.sessionStorage.getItem(ACCESS_CODE_KEY);
  } catch {
    return null;
  }
}

export function setAccessCode(code: string | null): void {
  try {
    if (code) {
      window.sessionStorage.setItem(ACCESS_CODE_KEY, code);
    } else {
      window.sessionStorage.removeItem(ACCESS_CODE_KEY);
    }
  } catch {
    // Nothing to do: the code is asked for again next time.
  }
}

const APPROVER_KEY = "argus.approver";

/** The name given with the last decision in this browser session, to offer again. */
export function getApproverName(): string {
  try {
    return window.sessionStorage.getItem(APPROVER_KEY) ?? "";
  } catch {
    return "";
  }
}

function rememberApproverName(name: string): void {
  try {
    window.sessionStorage.setItem(APPROVER_KEY, name);
  } catch {
    // Nothing to do: the name is typed again next time.
  }
}

function postJson<T>(path: string, body: unknown, protectedCall = false): Promise<T> {
  const code = protectedCall ? getAccessCode() : null;
  return request<T>(path, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...(code ? { "X-Access-Code": code } : {}),
    },
    body: JSON.stringify(body),
  });
}

/** How many incidents the dashboard keeps; the case files page asks for more. */
export const DASHBOARD_INCIDENTS = 50;

/** The newest incidents first, at most `limit` of them (the backend allows 1 to 500). */
export function listIncidents(limit = DASHBOARD_INCIDENTS): Promise<Incident[]> {
  return request<Incident[]>(`/incidents?limit=${limit}`);
}

/** The graveyard: every app of every watched namespace, with its grave. */
export function listApps(): Promise<AppsResponse> {
  return request<AppsResponse>("/apps");
}

export function getIncident(id: string): Promise<Incident> {
  return request<Incident>(`/incidents/${encodeURIComponent(id)}`);
}

export function getIncidentEvents(id: string): Promise<IncidentEvent[]> {
  return request<IncidentEvent[]>(`/incidents/${encodeURIComponent(id)}/events`);
}

/** "Summon test incident": start an investigation for a fake scenario. */
export function summonIncident(scenario: Scenario): Promise<Incident> {
  return postJson<Incident>("/incidents", { scenario }, true);
}

/**
 * Approve or reject a fix. The approver's name is recorded with the decision
 * (it is a record, not an authentication) and offered again in this session.
 */
export async function postDecision(
  id: string,
  approved: boolean,
  approver: string,
  reason?: string,
): Promise<Incident> {
  const trimmed = reason?.trim();
  const name = approver.trim();
  const incident = await postJson<Incident>(
    `/incidents/${encodeURIComponent(id)}/decision`,
    {
      approved,
      approver: name,
      ...(trimmed ? { reason: trimmed } : {}),
    },
    true,
  );
  rememberApproverName(name);
  return incident;
}

export function getHealth(): Promise<Health> {
  return request<Health>("/health");
}

/** The Summoning Circle's checks. The backend keeps the answer for 10 seconds. */
export function getComponents(): Promise<Components> {
  return request<Components>("/health/components");
}

/** The demo's chaos buttons, and how long until each may be used again. */
export function listChaos(): Promise<ChaosList> {
  return request<ChaosList>("/chaos");
}

/** Break one demo app on purpose. Needs the access code. */
export function summonChaos(app: string): Promise<ChaosDone> {
  return postJson<ChaosDone>(`/chaos/${encodeURIComponent(app)}`, {}, true);
}

export interface EventStreamHandlers {
  onEvent: (event: AgentEvent) => void;
  /** Called every time the connection is (re)established. */
  onOpen?: () => void;
  /** Called when the connection drops; the browser reconnects by itself. */
  onError?: () => void;
}

function isAgentEvent(value: unknown): value is AgentEvent {
  if (!value || typeof value !== "object") {
    return false;
  }
  const candidate = value as Record<string, unknown>;
  return typeof candidate.type === "string" && typeof candidate.incident_id === "string";
}

/**
 * Open the live event stream. Agent events are unnamed SSE messages, so they
 * all arrive in `onmessage`. Returns a function that closes the stream.
 */
export function openEventStream(handlers: EventStreamHandlers): () => void {
  const source = new EventSource(`${API}/stream`);

  source.onopen = () => handlers.onOpen?.();
  source.onerror = () => handlers.onError?.();
  source.onmessage = (message: MessageEvent<string>) => {
    let parsed: unknown;
    try {
      parsed = JSON.parse(message.data);
    } catch {
      return; // Ignore anything that is not JSON.
    }
    if (isAgentEvent(parsed)) {
      handlers.onEvent(parsed);
    }
  };

  return () => source.close();
}
