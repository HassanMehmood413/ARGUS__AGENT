import { describe, expect, it } from "vitest";

import { makeIncident, oomEvidence } from "../test/fixtures";
import type { Evidence } from "../types/incident";
import {
  actionLabel,
  formatConfidence,
  formatDuration,
  isOpen,
  podStatus,
  SEVERITY_FOG,
  targetName,
} from "./format";

function withPod(phase: string, lastTerminationReason: string | null = null): Evidence {
  return {
    ...oomEvidence,
    pod: { ...oomEvidence.pod!, phase, lastTerminationReason },
  };
}

describe("podStatus", () => {
  it.each([
    ["CrashLoopBackOff", null, "💀", "CrashLoopBackOff"],
    ["CrashLoopBackOff", "OOMKilled", "🧟", "OOMKilled"],
    ["Pending", null, "🪦", "Pending"],
    ["Running", null, "✅", "Running"],
    ["ImagePullBackOff", null, "🕸️", "ImagePullBackOff"],
    ["SomethingNew", null, "❔", "SomethingNew"],
  ])("maps phase %s (last termination %s) to %s %s", (phase, termination, icon, label) => {
    const incident = makeIncident({ evidence: withPod(phase, termination) });
    expect(podStatus(incident)).toEqual({ icon, label });
  });

  it("says so when the incident has not been inspected yet", () => {
    expect(podStatus(makeIncident({ evidence: null })).label).toBe("Not inspected yet");
  });

  it("says so when no pod matched the alert", () => {
    const incident = makeIncident({ evidence: { ...oomEvidence, pod: null } });
    expect(podStatus(incident).label).toBe("Pod not found");
  });
});

describe("labels and formatting", () => {
  it("prefers the deployment name over the alert target", () => {
    expect(targetName(makeIncident({ deploymentName: "web", podName: "web-abc" }))).toBe("web");
    expect(targetName(makeIncident({ deploymentName: null, podName: "web-abc" }))).toBe("web-abc");
  });

  it("turns an action name into words", () => {
    expect(actionLabel("restart_deployment")).toBe("Restart deployment");
    expect(actionLabel("set_memory_limit")).toBe("Set memory limit");
  });

  it("formats confidence as a percentage", () => {
    expect(formatConfidence(1)).toBe("100%");
    expect(formatConfidence(0.826)).toBe("83%");
    expect(formatConfidence(null)).toBe("—");
  });

  it("formats durations in seconds, then minutes", () => {
    expect(formatDuration("2026-11-22T08:00:00Z", "2026-11-22T08:00:04.2Z")).toBe("4.2 s");
    expect(formatDuration("2026-11-22T08:00:00Z", "2026-11-22T08:03:30Z")).toBe("3.5 min");
    expect(formatDuration("2026-11-22T08:00:05Z", "2026-11-22T08:00:00Z")).toBe("—");
  });

  it("knows which statuses are still open", () => {
    expect(isOpen("pending")).toBe(true);
    expect(isOpen("investigating")).toBe(true);
    expect(isOpen("awaiting_approval")).toBe(true);
    expect(isOpen("resolved")).toBe(false);
    expect(isOpen("rejected")).toBe(false);
    expect(isOpen("failed")).toBe(false);
  });

  it("makes the fog denser as severity rises", () => {
    const density = (cls: string) => Number(cls.replace("opacity-", ""));
    expect(density(SEVERITY_FOG.low)).toBeLessThan(density(SEVERITY_FOG.medium));
    expect(density(SEVERITY_FOG.medium)).toBeLessThan(density(SEVERITY_FOG.high));
    expect(density(SEVERITY_FOG.high)).toBeLessThan(density(SEVERITY_FOG.critical));
  });
});
