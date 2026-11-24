/**
 * The timing of the hero's 3D story, in seconds of one loop. The scene moves by it
 * and the status card, the app list and the captions follow it, so all of them
 * always tell the same moment.
 *
 * Customer traffic flows through the ingress to four apps; a pod of payments stops
 * answering and the requests sent to it wait; the alert reaches Argus, which flies
 * over, finds the cause and restarts the pod (a restart is low risk, so it acts at
 * once); the waiting requests go through and traffic flows to all four again.
 *
 * Every beat of the status card stays up for at least MIN_BEAT_SECONDS and every
 * caption under the scene for at least MIN_STEP_SECONDS, so a visitor can read them.
 */
export const LOOP_SECONDS = 18.5;

/** How long the shortest beat and the shortest caption stay up (story.test.ts). */
export const MIN_BEAT_SECONDS = 2.5;
export const MIN_STEP_SECONDS = 3.5;

export const T = {
  /** A pod of payments stops answering. */
  dies: 3.5,
  /** The alert runs along the line from payments to Argus... */
  alert: 4.1,
  /** ...and reaches it: its eyes are awake, and it looks at payments. */
  alerted: 5.3,
  /** The requests sent to payments are seen waiting. */
  waiting: 6.1,
  /** Argus flies over: it is fixing it. */
  argus: 8.7,
  /** Argus reads the evidence: the scan. */
  scan: 9.7,
  /** The restart: the frozen pod sinks... */
  restart: 11.1,
  /** ...and a new one rises. */
  rises: 11.9,
  /** Healthy, checked: the waiting requests go through. */
  verified: 12.9,
  /** Argus is back over the ingress. */
  home: 14.1,
  /** "Recovered" turns back into "Healthy" in the app list. */
  settled: 16.5,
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
 * always, (t % L + L) % L can come out a hair below t, a beat early.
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
