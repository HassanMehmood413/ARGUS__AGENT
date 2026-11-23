/**
 * The timing of the hero's 3D story, in seconds of one loop. The scene moves by it
 * and the status card, the app list and the captions follow it, so all of them
 * always tell the same moment.
 *
 * Customer traffic flows through the ingress to four apps; a pod of payments stops
 * answering and the requests sent to it wait; the alert reaches Argus, which flies
 * over, finds the cause and restarts the pod (a restart is low risk, so it acts at
 * once); the waiting requests go through and traffic flows to all four again.
 */
export const LOOP_SECONDS = 13;

export const T = {
  /** A pod of payments stops answering. */
  dies: 3.5,
  /** The alert runs along the line from payments to Argus. */
  alert: 4.1,
  /** The requests sent to payments are seen waiting. */
  waiting: 4.4,
  /** Argus flies over: it is fixing it. */
  argus: 5.0,
  /** Argus reads the evidence: the scan. */
  scan: 5.8,
  /** The restart: the frozen pod sinks... */
  restart: 6.6,
  /** ...and a new one rises. */
  rises: 7.2,
  /** Healthy, checked: the waiting requests go through. */
  verified: 7.8,
  /** Argus is back over the ingress. */
  home: 9.0,
  /** "Recovered" turns back into "Healthy" in the app list. */
  settled: 11.6,
} as const;

/** The status card's words change at each beat (CLUSTER_BEATS in content.ts). */
export type Beat = "flowing" | "failure" | "waiting" | "fixing" | "fixed";

const BEATS: readonly (readonly [Beat, number])[] = [
  ["flowing", 0],
  ["failure", T.dies],
  ["waiting", T.waiting],
  ["fixing", T.argus],
  ["fixed", T.verified],
];

/**
 * The moment within the loop. The loop is added only for a negative time: added
 * always, (4.4 % 13 + 13) % 13 comes out as 4.3999..., a beat early by a hair.
 */
const inLoop = (seconds: number) => {
  const t = seconds % LOOP_SECONDS;
  return t < 0 ? t + LOOP_SECONDS : t;
};

/** The beat at a moment of the loop. */
export function beatAt(seconds: number): Beat {
  const t = inLoop(seconds);
  let beat: Beat = "flowing";
  for (const [name, start] of BEATS) {
    if (t >= start) beat = name;
  }
  return beat;
}

/** The caption under the scene (CLUSTER_STORY) for a beat. */
export function stepOf(beat: Beat): number {
  switch (beat) {
    case "flowing":
      return 0;
    case "failure":
    case "waiting":
      return 1;
    case "fixing":
      return 2;
    case "fixed":
      return 3;
  }
}

export type AppHealth = "healthy" | "failing" | "restarting" | "recovered";

/** What the app list says about payments at a moment of the loop. */
export function failingAppAt(seconds: number): AppHealth {
  const t = inLoop(seconds);
  if (t >= T.dies && t < T.argus) return "failing";
  if (t >= T.argus && t < T.verified) return "restarting";
  if (t >= T.verified && t < T.settled) return "recovered";
  return "healthy";
}
