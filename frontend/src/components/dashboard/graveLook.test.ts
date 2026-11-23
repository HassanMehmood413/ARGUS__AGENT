import { describe, expect, it } from "vitest";

import type { GraveState } from "../../types/apps";
import type { IncidentStatus } from "../../types/incident";
import { FOG_OPACITY, GRAVE_LOOK, groupOf, GROUPS, STATUS_LOOK } from "./graveLook";

const ALL_STATES = Object.keys(GRAVE_LOOK) as GraveState[];

describe("how the graves look", () => {
  it("knows all thirteen states the backend sends", () => {
    expect(ALL_STATES.sort()).toEqual(
      [
        "awaiting_approval",
        "bad_release",
        "crash_loop",
        "fixing",
        "healthy",
        "investigating",
        "needs_human",
        "not_responding",
        "out_of_memory",
        "resolved",
        "starting",
        "unhealthy",
        "verifying",
      ].sort(),
    );
  });

  it("says every state in words and gives it an icon", () => {
    for (const state of ALL_STATES) {
      const look = GRAVE_LOOK[state];
      expect(look.words.trim(), state).not.toBe("");
      expect(look.icon, state).toBeTruthy();
      expect(look.words, state).not.toMatch(/[—–]/);
    }
  });

  it("puts every state in exactly one group of the legend", () => {
    const listed = GROUPS.flatMap((group) => group.states);
    expect(listed.sort()).toEqual([...ALL_STATES].sort());
    expect(new Set(listed).size).toBe(listed.length);
  });

  it("fills with orange only what waits for a person", () => {
    const attention = ALL_STATES.filter((state) => GRAVE_LOOK[state].tone === "attention");
    expect(attention).toEqual(["awaiting_approval"]);
    expect(groupOf("awaiting_approval")).toBe("needsYou");
    expect(groupOf("needs_human")).toBe("needsYou");
    expect(groupOf("fixing")).toBe("atWork");
    expect(groupOf("crash_loop")).toBe("broken");
    expect(groupOf("resolved")).toBe("calm");
  });

  it("makes the fog thicker as the severity rises", () => {
    const density = (cls: string) => Number(cls.replace("opacity-", ""));
    expect(density(FOG_OPACITY.low)).toBeLessThan(density(FOG_OPACITY.medium));
    expect(density(FOG_OPACITY.medium)).toBeLessThan(density(FOG_OPACITY.high));
    expect(density(FOG_OPACITY.high)).toBeLessThan(density(FOG_OPACITY.critical));
  });

  it("gives every incident status an icon and a tone", () => {
    const statuses: IncidentStatus[] = [
      "pending",
      "investigating",
      "awaiting_approval",
      "fixing",
      "verifying",
      "resolved",
      "rejected",
      "escalated",
      "failed",
    ];
    for (const status of statuses) {
      expect(STATUS_LOOK[status].icon, status).toBeTruthy();
    }
    expect(STATUS_LOOK.awaiting_approval.tone).toBe("attention");
  });
});
