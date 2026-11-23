import { describe, expect, it } from "vitest";

import { CLUSTER_STORY } from "../content";
import { LOOP_SECONDS, STEP_STARTS, T, stepAt } from "./story";

describe("The hero's story timing", () => {
  it("has one caption per step", () => {
    expect(STEP_STARTS).toHaveLength(CLUSTER_STORY.length);
  });

  it("tells the steps in order, each from its own start", () => {
    expect(stepAt(0)).toBe(0);
    expect(stepAt(T.dies - 0.01)).toBe(0);
    expect(stepAt(T.dies)).toBe(1);
    expect(stepAt(T.argus)).toBe(2);
    expect(stepAt(T.restart)).toBe(2);
    expect(stepAt(T.verified)).toBe(3);
    expect(stepAt(LOOP_SECONDS - 0.01)).toBe(3);
  });

  it("starts again at the beginning of every loop", () => {
    expect(stepAt(LOOP_SECONDS)).toBe(0);
    expect(stepAt(LOOP_SECONDS * 3 + T.argus)).toBe(2);
  });

  it("keeps the moments of the story in the order they happen", () => {
    const moments = [T.dies, T.argus, T.scan, T.restart, T.rises, T.verified, T.home];
    expect([...moments].sort((a, b) => a - b)).toEqual(moments);
    expect(T.home).toBeLessThan(LOOP_SECONDS);
  });
});
