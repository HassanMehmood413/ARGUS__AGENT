import { describe, expect, it } from "vitest";

import { CLUSTER_BEATS, CLUSTER_STORY } from "../content";
import { beatAt, failingAppAt, LOOP_SECONDS, stepOf, T, type Beat } from "./story";

describe("The hero's story timing", () => {
  it("goes through its beats in order: failure, traffic waiting, Argus fixing, fixed", () => {
    expect(beatAt(0)).toBe("flowing");
    expect(beatAt(T.dies - 0.01)).toBe("flowing");
    expect(beatAt(T.dies)).toBe("failure");
    expect(beatAt(T.waiting)).toBe("waiting");
    expect(beatAt(T.argus)).toBe("fixing");
    expect(beatAt(T.restart)).toBe("fixing");
    expect(beatAt(T.verified)).toBe("fixed");
    expect(beatAt(LOOP_SECONDS - 0.01)).toBe("fixed");
  });

  it("starts again at the beginning of every loop", () => {
    expect(beatAt(LOOP_SECONDS)).toBe("flowing");
    expect(beatAt(LOOP_SECONDS * 3 + T.argus)).toBe("fixing");
  });

  it("has words for every beat, and a caption for every step", () => {
    const beats: Beat[] = ["flowing", "failure", "waiting", "fixing", "fixed"];
    for (const beat of beats) {
      expect(CLUSTER_BEATS[beat].title).not.toBe("");
      expect(CLUSTER_STORY[stepOf(beat)]).toBeDefined();
    }
    expect(beats.map(stepOf)).toEqual([0, 1, 1, 2, 3]);
  });

  it("keeps the moments of the story in the order they happen", () => {
    const moments = [
      T.dies,
      T.alert,
      T.waiting,
      T.argus,
      T.scan,
      T.restart,
      T.rises,
      T.verified,
      T.home,
      T.settled,
    ];
    expect([...moments].sort((a, b) => a - b)).toEqual(moments);
    expect(T.settled).toBeLessThan(LOOP_SECONDS);
  });

  it("tells the app list what payments is going through", () => {
    expect(failingAppAt(0)).toBe("healthy");
    expect(failingAppAt(T.dies)).toBe("failing");
    expect(failingAppAt(T.argus)).toBe("restarting");
    expect(failingAppAt(T.verified)).toBe("recovered");
    expect(failingAppAt(T.settled)).toBe("healthy");
    expect(failingAppAt(LOOP_SECONDS + T.dies)).toBe("failing");
  });
});
