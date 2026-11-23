/**
 * The timing of the hero's 3D story, in seconds of one loop. The scene moves by it
 * and the captions and cards follow it, so all of them always tell the same moment.
 *
 * Customer traffic flows through the ingress to four apps; a pod of payments stops
 * answering and the requests sent to it fail; the alert reaches Argus, which flies
 * over, finds the cause and restarts the pod (a restart is low risk, so it acts at
 * once); the new pod is checked and traffic flows to all four again.
 */
export const LOOP_SECONDS = 13;

export const T = {
  /** A pod of payments stops answering: requests sent to it start failing. */
  dies: 3.5,
  /** The alert runs along the line from payments to Argus. */
  alert: 4.1,
  /** Argus takes the pod out of service and flies over. */
  argus: 5.0,
  /** Argus reads the evidence: the scan. */
  scan: 5.8,
  /** The restart: the frozen pod sinks... */
  restart: 6.6,
  /** ...and a new one rises. */
  rises: 7.2,
  /** Healthy, checked, back in service. */
  verified: 7.8,
  /** Argus is back over the ingress. */
  home: 9.0,
  /** "Recovered" turns back into "Healthy" in the status card. */
  settled: 11.6,
} as const;

/** When each caption starts (CLUSTER_STORY in content.ts has the words). */
export const STEP_STARTS = [0, T.dies, T.argus, T.verified] as const;

/** The caption to show at a moment of the loop. */
export function stepAt(seconds: number): number {
  const t = ((seconds % LOOP_SECONDS) + LOOP_SECONDS) % LOOP_SECONDS;
  let step = 0;
  STEP_STARTS.forEach((start, index) => {
    if (t >= start) step = index;
  });
  return step;
}

export type AppHealth = "healthy" | "failing" | "restarting" | "recovered";

/** What the status card says about the app whose pod fails, at a moment of the loop. */
export function failingAppAt(seconds: number): AppHealth {
  const t = ((seconds % LOOP_SECONDS) + LOOP_SECONDS) % LOOP_SECONDS;
  if (t >= T.dies && t < T.argus) return "failing";
  if (t >= T.argus && t < T.verified) return "restarting";
  if (t >= T.verified && t < T.settled) return "recovered";
  return "healthy";
}
