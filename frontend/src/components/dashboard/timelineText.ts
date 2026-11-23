/** The case file's words for events and fixes, kept apart from how they are drawn. */

import { ACTION_STATUS_LABEL, actionLabel } from "../../lib/format";
import type { ActionRecord, AgentEventType, IncidentEvent } from "../../types/incident";

function channelName(channel: unknown): string {
  if (channel === "slack") return "Slack";
  if (channel === "telegram") return "Telegram";
  return "the webhook";
}

/** The fix_applied event in words, from the status of each action. */
function describeFix(results: unknown): string {
  const statuses = Array.isArray(results)
    ? results.map((result) => (result as Partial<ActionRecord>).status)
    : [];
  if (statuses.length > 0 && statuses.every((status) => status === "dry_run")) {
    return "Dry run: the fix was recorded, nothing was changed";
  }
  if (statuses.length > 0 && statuses.every((status) => status === "applied")) {
    return "The fix was applied";
  }
  const last = statuses.at(-1);
  return last ? `The fix stopped: ${ACTION_STATUS_LABEL[last]}` : "The fix finished";
}

/** One line of plain text for an event in the timeline. */
export function describeEvent(event: IncidentEvent): string {
  const payload = event.payload;
  switch (event.type) {
    case "node_entered":
      return payload.node === "start"
        ? "Investigation started"
        : `Step finished: ${String(payload.node ?? "unknown")}`;
    case "llm_called":
      return (
        `LLM call ${String(payload.attempt ?? "?")} to ${String(payload.model ?? "the model")}: ` +
        `${payload.outcome === "ok" ? "answered" : `failed (${String(payload.outcome)})`} ` +
        `in ${String(payload.duration_ms ?? "?")} ms`
      );
    case "analysis_complete":
      return `Diagnosis: ${String(payload.root_cause ?? "analysis complete")}`;
    case "fix_proposed":
      return payload.held_back
        ? `A fix was proposed. ${String(payload.held_back)}`
        : "A fix was proposed";
    case "awaiting_approval":
      return "Waiting for a human to approve the fix";
    case "decision_recorded": {
      const verdict = payload.decision === "approved" ? "Approved" : "Rejected";
      const reason = payload.reason ? `: ${String(payload.reason)}` : "";
      return `${verdict} by ${String(payload.approver ?? "an unnamed approver")}${reason}`;
    }
    case "action_finished": {
      const status = payload.status as ActionRecord["status"] | undefined;
      const label = status ? (ACTION_STATUS_LABEL[status] ?? status) : "finished";
      return `${actionLabel(String(payload.name ?? "action"))}: ${label}. ${String(payload.message ?? "")}`.trim();
    }
    case "fix_started":
      return `Applying the fix: ${
        Array.isArray(payload.actions) ? payload.actions.map(String).join(", ") : "the fix"
      }`;
    case "fix_applied":
      return describeFix(payload.results);
    case "verification_started":
      return `Watching the app recover (up to ${String(payload.timeout_seconds ?? "?")} s)`;
    case "verification_finished":
      return payload.outcome === "healthy"
        ? `The app is healthy again (checked for ${String(payload.seconds ?? "?")} s)`
        : `The app did not recover within ${String(payload.seconds ?? "?")} s`;
    case "escalated":
      return `Handed to a human: ${String(payload.reason ?? "no safe fix is known")}`;
    case "notification_sent":
      return `Notified ${channelName(payload.channel)}`;
    case "notification_failed":
      return `Could not notify ${channelName(payload.channel)} (${String(payload.kind ?? "error")})`;
    case "report_written":
      return `Report written (status: ${String(payload.status ?? "unknown")})`;
    case "error":
      return `Error: ${String(payload.message ?? "unknown error")}`;
    default:
      return event.type;
  }
}

/**
 * How loud an event is in the timeline: orange where a person is asked for
 * something, white where the incident took a turn, grey for the steps between.
 */
export type EventWeight = "attention" | "turn" | "step";

const TURNS: ReadonlySet<AgentEventType> = new Set([
  "decision_recorded",
  "action_finished",
  "fix_applied",
  "verification_finished",
  "escalated",
  "report_written",
  "error",
]);

export function eventWeight(type: AgentEventType): EventWeight {
  if (type === "awaiting_approval") return "attention";
  return TURNS.has(type) ? "turn" : "step";
}

/** What the escalation section says about the cluster, from what the fix did. */
export function escalationNote(actions: ActionRecord[]): string {
  if (actions.some((record) => record.status === "uncertain")) {
    return "A change may or may not have been made: check the Deployment before acting.";
  }
  if (actions.some((record) => record.status === "applied")) {
    return "Argus changed the Deployment: see What Argus changed.";
  }
  return "Nothing was changed.";
}
