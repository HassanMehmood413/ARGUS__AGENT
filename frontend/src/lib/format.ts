/**
 * Plain-language labels for the values the API returns.
 *
 * Every icon used in the dashboard is paired with one of these labels, so no
 * state is ever shown by an emoji or a colour alone.
 */

import type {
  ActionStatus,
  Diagnosis,
  Incident,
  IncidentStatus,
  Risk,
  Scenario,
  Severity,
} from "../types/incident";

export const STATUS_LABEL: Record<IncidentStatus, string> = {
  pending: "Waiting to start",
  investigating: "Investigating",
  awaiting_approval: "Waiting for approval",
  fixing: "Applying the fix",
  verifying: "Checking the fix",
  resolved: "Resolved",
  rejected: "Fix rejected",
  escalated: "Needs a human",
  failed: "Failed",
};

export const ACTION_STATUS_LABEL: Record<ActionStatus, string> = {
  dry_run: "Dry run",
  applied: "Applied",
  refused: "Refused",
  failed: "Failed",
  uncertain: "Outcome unknown",
};

export const SEVERITY_LABEL: Record<Severity, string> = {
  low: "Low",
  medium: "Medium",
  high: "High",
  critical: "Critical",
};

export const RISK_LABEL: Record<Risk, string> = {
  low: "Low risk",
  medium: "Medium risk",
  high: "High risk",
};

export const SCENARIOS: { value: Scenario; label: string; hint: string }[] = [
  {
    value: "crash_loop",
    label: "Crash loop",
    hint: "crash-wraith exits by itself. No safe fix exists, so Argus hands it to a human.",
  },
  {
    value: "oom",
    label: "Out of memory",
    hint: "memory-zombie is OOM-killed. Medium-risk memory fix, needs your approval.",
  },
  {
    value: "bad_release",
    label: "Bad release",
    hint: "cursed-release cannot start. Medium-risk rollback, needs your approval.",
  },
  {
    value: "not_responding",
    label: "Not responding",
    hint: "frozen-specter runs but answers nothing. Low-risk restart, applied automatically.",
  },
];

export interface PodStatus {
  icon: string;
  label: string;
}

/** The pod's state as an icon plus the Kubernetes term (spec R8.4). */
export function podStatus(incident: Incident): PodStatus {
  const pod = incident.evidence?.pod;
  if (!pod) {
    return incident.evidence
      ? { icon: "❔", label: "Pod not found" }
      : { icon: "⏳", label: "Not inspected yet" };
  }
  if (pod.lastTerminationReason === "OOMKilled") {
    return { icon: "🧟", label: "OOMKilled" };
  }
  // A crash-looping pod has phase "Running"; `status` is what tells them apart.
  // Incidents stored before `status` existed carry it in `phase`.
  const status = pod.status || pod.phase;
  switch (status) {
    case "CrashLoopBackOff":
      return { icon: "💀", label: "CrashLoopBackOff" };
    case "Pending":
      return { icon: "🪦", label: "Pending" };
    case "Running":
      // A process that hangs is still "Running"; only readiness shows it.
      // (`pod.status` is empty on incidents stored before readiness was recorded.)
      return pod.status && !pod.ready
        ? { icon: "❄️", label: "Running, not ready" }
        : { icon: "✅", label: "Running" };
    case "ImagePullBackOff":
    case "ErrImagePull":
    case "InvalidImageName":
      return { icon: "🕸️", label: status };
    default:
      return { icon: "❔", label: status };
  }
}

/** `67108864` → `64 Mi`. */
export function formatBytes(bytes: number | null): string {
  if (bytes === null) {
    return "unknown";
  }
  const mebibytes = bytes / (1024 * 1024);
  return `${mebibytes >= 10 ? Math.round(mebibytes) : mebibytes.toFixed(1)} Mi`;
}

/** Memory use against its limit: `61 Mi of 64 Mi (95%)`. */
export function formatMemoryUse(usage: number | null, limit: number | null): string {
  if (usage === null && limit === null) {
    return "unknown";
  }
  if (usage === null) {
    return `no usage data, limit ${formatBytes(limit)}`;
  }
  if (limit === null || limit <= 0) {
    return `${formatBytes(usage)} (no limit)`;
  }
  return `${formatBytes(usage)} of ${formatBytes(limit)} (${Math.round((usage / limit) * 100)}%)`;
}

/** `12.5` → `13 m` (thousandths of a CPU core). */
export function formatMillicores(value: number | null): string {
  if (value === null) {
    return "unknown";
  }
  return `${value >= 10 ? Math.round(value) : value.toFixed(1)} m`;
}

/** Restarts per minute: `0.22` → `0.2 per minute`. */
export function formatRestartRate(value: number | null): string {
  return value === null ? "unknown" : `${value.toFixed(1)} per minute`;
}

/** Who produced a diagnosis, in words. */
export function diagnosisSource(diagnosis: Diagnosis): string {
  switch (diagnosis.source) {
    case "llm":
      return `${diagnosis.model ?? "the LLM"} (prompt ${diagnosis.promptVersion ?? "unknown"})`;
    case "fallback":
      return "the built-in rules, because the LLM was unavailable; any fix waits for approval";
    default:
      return "the built-in rules";
  }
}

/** The app an incident is about. */
export function targetName(incident: Incident): string {
  return incident.deploymentName ?? incident.podName;
}

/** `restart_deployment` → `Restart deployment`. */
export function actionLabel(action: string): string {
  const words = action.replaceAll("_", " ").trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export function formatConfidence(confidence: number | null): string {
  return confidence === null ? "unknown" : `${Math.round(confidence * 100)}%`;
}

export function formatTime(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString();
}

/** Seconds between two ISO timestamps, as "4.2 s" or "3.5 min". */
export function formatDuration(fromIso: string, toIso: string): string {
  const seconds = (new Date(toIso).getTime() - new Date(fromIso).getTime()) / 1000;
  if (Number.isNaN(seconds) || seconds < 0) {
    return "unknown";
  }
  return seconds < 90 ? `${seconds.toFixed(1)} s` : `${(seconds / 60).toFixed(1)} min`;
}

const OPEN_STATUSES: ReadonlySet<IncidentStatus> = new Set([
  "pending",
  "investigating",
  "awaiting_approval",
  "fixing",
  "verifying",
]);

export function isOpen(status: IncidentStatus): boolean {
  return OPEN_STATUSES.has(status);
}

const RELATIVE = new Intl.RelativeTimeFormat("en", { numeric: "auto" });

const TIME_STEPS: [Intl.RelativeTimeFormatUnit, number][] = [
  ["second", 60],
  ["minute", 60],
  ["hour", 24],
  ["day", 7],
  ["week", 4.35],
  ["month", 12],
];

/** Three minutes before `now` → `3 minutes ago`; less than 45 seconds → `now`. */
export function timeAgo(iso: string, now: number = Date.now()): string {
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) {
    return iso;
  }
  let value = (then - now) / 1000;
  if (Math.abs(value) < 45) {
    return RELATIVE.format(0, "second");
  }
  for (const [unit, size] of TIME_STEPS) {
    if (Math.abs(value) < size) {
      return RELATIVE.format(Math.round(value), unit);
    }
    value /= size;
  }
  return RELATIVE.format(Math.round(value), "year");
}
