import { describe, expect, it } from "vitest";

import { makeIncident, oomEvidence } from "../test/fixtures";
import type { Evidence } from "../types/incident";
import {
  actionLabel,
  diagnosisSource,
  formatBytes,
  formatConfidence,
  formatDuration,
  formatMemoryUse,
  formatMillicores,
  formatRestartRate,
  isOpen,
  podStatus,
  SOURCE_LABEL,
  targetName,
  timeAgo,
  withoutDashes,
} from "./format";

function withPod(
  status: string,
  lastTerminationReason: string | null = null,
  phase = "Running",
  ready = status === "Running",
): Evidence {
  return {
    ...oomEvidence,
    pod: { ...oomEvidence.pod!, phase, status, lastTerminationReason, ready },
  };
}

describe("podStatus", () => {
  it.each([
    ["CrashLoopBackOff", null, "crash_loop", "CrashLoopBackOff"],
    ["CrashLoopBackOff", "OOMKilled", "out_of_memory", "OOMKilled"],
    ["Pending", null, "starting", "Pending"],
    ["Running", null, "healthy", "Running"],
    ["ImagePullBackOff", null, "bad_release", "ImagePullBackOff"],
    ["ErrImagePull", null, "bad_release", "ErrImagePull"],
    ["SomethingNew", null, "unhealthy", "SomethingNew"],
  ])("maps status %s (last termination %s) to %s %s", (status, termination, state, label) => {
    const incident = makeIncident({ evidence: withPod(status, termination) });
    expect(podStatus(incident)).toEqual({ state, label });
  });

  it("does not call a crash-looping pod healthy because its phase is Running", () => {
    const incident = makeIncident({ evidence: withPod("CrashLoopBackOff", "Error", "Running") });
    expect(podStatus(incident).label).toBe("CrashLoopBackOff");
  });

  it("does not call a pod that runs but is not ready healthy", () => {
    const incident = makeIncident({ evidence: withPod("Running", null, "Running", false) });
    expect(podStatus(incident)).toEqual({ state: "not_responding", label: "Running, not ready" });
  });

  it("shows a running pod of an older incident, stored without readiness, as running", () => {
    const incident = makeIncident({ evidence: withPod("", null, "Running", false) });
    expect(podStatus(incident)).toEqual({ state: "healthy", label: "Running" });
  });

  it("falls back to the phase for incidents stored before the status field existed", () => {
    const incident = makeIncident({ evidence: withPod("", null, "ImagePullBackOff") });
    expect(podStatus(incident)).toEqual({ state: "bad_release", label: "ImagePullBackOff" });
  });

  it("says so when the incident has not been inspected yet", () => {
    expect(podStatus(makeIncident({ evidence: null })).label).toBe("Not inspected yet");
  });

  it("says so when no pod matched the alert", () => {
    const incident = makeIncident({ evidence: { ...oomEvidence, pod: null } });
    expect(podStatus(incident).label).toBe("Pod not found");
  });
});

describe("diagnosisSource", () => {
  const base = makeIncident().diagnosis!;

  it("names the model and the prompt of an LLM diagnosis", () => {
    const diagnosis = {
      ...base,
      source: "llm" as const,
      model: "openai/gpt-4o-mini",
      promptVersion: "diagnosis.v1",
    };
    expect(diagnosisSource(diagnosis)).toBe("openai/gpt-4o-mini (prompt diagnosis.v1)");
  });

  it("says when the rules stood in for the LLM", () => {
    expect(diagnosisSource({ ...base, source: "fallback" })).toMatch(
      /because the LLM was unavailable; any fix waits for approval/,
    );
  });

  it("names the built-in rules", () => {
    expect(diagnosisSource(base)).toBe("the built-in rules");
  });
});

describe("labels and formatting", () => {
  it("prefers the deployment name over the alert target", () => {
    expect(targetName(makeIncident({ deploymentName: "web", podName: "web-abc" }))).toBe("web");
    expect(targetName(makeIncident({ deploymentName: null, podName: "web-abc" }))).toBe("web-abc");
  });

  it("says who reported the problem", () => {
    expect(SOURCE_LABEL.alertmanager).toBe("From an alert");
    expect(SOURCE_LABEL.manual).toBe("Started by hand");
    expect(SOURCE_LABEL.watcher).toBe("Seen by Argus");
  });

  it("turns an action name into words", () => {
    expect(actionLabel("restart_deployment")).toBe("Restart deployment");
    expect(actionLabel("set_memory_limit")).toBe("Set memory limit");
  });

  it("formats confidence as a percentage", () => {
    expect(formatConfidence(1)).toBe("100%");
    expect(formatConfidence(0.826)).toBe("83%");
    expect(formatConfidence(null)).toBe("unknown");
  });

  it("formats durations in seconds, then minutes", () => {
    expect(formatDuration("2026-11-22T08:00:00Z", "2026-11-22T08:00:04.2Z")).toBe("4.2 s");
    expect(formatDuration("2026-11-22T08:00:00Z", "2026-11-22T08:03:30Z")).toBe("3.5 min");
    expect(formatDuration("2026-11-22T08:00:05Z", "2026-11-22T08:00:00Z")).toBe("unknown");
  });

  it("formats memory against its limit", () => {
    const mib = 1024 * 1024;
    expect(formatBytes(64 * mib)).toBe("64 Mi");
    expect(formatBytes(0.5 * mib)).toBe("0.5 Mi");
    expect(formatBytes(null)).toBe("unknown");
    expect(formatMemoryUse(61 * mib, 64 * mib)).toBe("61 Mi of 64 Mi (95%)");
    expect(formatMemoryUse(null, 64 * mib)).toBe("no usage data, limit 64 Mi");
    expect(formatMemoryUse(20 * mib, null)).toBe("20 Mi (no limit)");
    expect(formatMemoryUse(null, null)).toBe("unknown");
  });

  it("formats CPU and restart rate", () => {
    expect(formatMillicores(38)).toBe("38 m");
    expect(formatMillicores(0.15)).toBe("0.1 m");
    expect(formatMillicores(null)).toBe("unknown");
    expect(formatRestartRate(0.22)).toBe("0.2 per minute");
    expect(formatRestartRate(null)).toBe("unknown");
  });

  it("knows which statuses are still open", () => {
    expect(isOpen("pending")).toBe(true);
    expect(isOpen("investigating")).toBe(true);
    expect(isOpen("awaiting_approval")).toBe(true);
    expect(isOpen("resolved")).toBe(false);
    expect(isOpen("rejected")).toBe(false);
    expect(isOpen("escalated")).toBe(false);
    expect(isOpen("failed")).toBe(false);
  });

  it("writes the model's prose without em dashes", () => {
    expect(withoutDashes("The limit is too low — the app needs 96–128Mi")).toBe(
      "The limit is too low, the app needs 96-128Mi",
    );
    expect(withoutDashes("plain words stay")).toBe("plain words stay");
  });

  it("says how long ago something happened", () => {
    const now = Date.parse("2026-11-23T12:00:00Z");
    expect(timeAgo("2026-11-23T11:59:30Z", now)).toBe("now");
    expect(timeAgo("2026-11-23T11:59:10Z", now)).toBe("50 seconds ago");
    expect(timeAgo("2026-11-23T11:59:00Z", now)).toBe("1 minute ago");
    expect(timeAgo("2026-11-23T11:57:00Z", now)).toBe("3 minutes ago");
    expect(timeAgo("2026-11-23T09:00:00Z", now)).toBe("3 hours ago");
    expect(timeAgo("2026-11-22T12:00:00Z", now)).toBe("yesterday");
    expect(timeAgo("2026-11-02T12:00:00Z", now)).toBe("3 weeks ago");
    expect(timeAgo("not a time", now)).toBe("not a time");
  });
});
