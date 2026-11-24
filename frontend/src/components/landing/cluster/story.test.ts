import { describe, expect, it } from "vitest";

import { CLUSTER_BEATS, CLUSTER_STORY } from "../content";
import {
  beatAt,
  failingAppAt,
  LOOP_SECONDS,
  MIN_BEAT_SECONDS,
  MIN_STEP_SECONDS,
  stepOf,
  T,
  type Beat,
} from "./story";

/** What is shown during one loop, in order, and for how long: sampled every 10 ms. */
function spans<K>(shownAt: (seconds: number) => K): { shown: K; seconds: number }[] {
  const out: { shown: K; samples: number }[] = [];
  for (let sample = 0; sample < Math.round(LOOP_SECONDS * 100); sample += 1) {
    const shown = shownAt(sample / 100);
    const last = out.at(-1);
    if (last && last.shown === shown) last.samples += 1;
    else out.push({ shown, samples: 1 });
  }
  return out.map(({ shown, samples }) => ({ shown, seconds: samples / 100 }));
}

describe("The hero's story timing", () => {
  it("keeps every beat and every caption up long enough to read", () => {
    const beats = spans(beatAt);
    expect(beats.map((span) => span.shown)).toEqual(["flowing", "failure", "waiting", "fixing", "fixed"]);
    for (const span of beats) {
      expect(span.seconds, span.shown).toBeGreaterThanOrEqual(MIN_BEAT_SECONDS);
    }

    const captions = spans((seconds) => stepOf(beatAt(seconds)));
    expect(captions.map((span) => span.shown)).toEqual([0, 1, 2, 3]);
    for (const span of captions) {
      expect(span.seconds, `caption ${span.shown + 1}`).toBeGreaterThanOrEqual(MIN_STEP_SECONDS);
    }
  });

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
      T.alerted,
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
