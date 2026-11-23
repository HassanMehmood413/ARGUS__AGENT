/**
 * The timing of the hero's 3D story, in seconds of one loop. The scene moves by it
 * and the captions follow it, so both always tell the same moment.
 *
 * Traffic flows to four pods; one stops answering and its requests fail; Argus
 * comes, finds the cause and restarts it (a restart is low risk, so it acts at
 * once); the new pod is checked and traffic flows to all four again.
 */
export const LOOP_SECONDS = 13;

export const T = {
  /** The pod stops answering: requests sent to it start failing. */
  dies: 3.5,
  /** Argus takes it out of service and flies over. */
  argus: 5.0,
  /** Argus reads the evidence: the scan. */
  scan: 5.8,
  /** The restart: the frozen pod sinks... */
  restart: 6.6,
  /** ...and a new one rises. */
  rises: 7.2,
  /** Healthy, checked, back in service. */
  verified: 7.8,
  /** Argus is back on its perch. */
  home: 9.0,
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
