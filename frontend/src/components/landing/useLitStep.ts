import { useEffect, useState } from "react";

/**
 * Which of `count` items is lit: one after another, every `everyMs` milliseconds,
 * round and round, while `running` is true. Null when it is not running (off
 * screen, or with reduced motion): then nothing is lit and everything simply stands.
 */
export function useLitStep(running: boolean, count: number, everyMs: number): number | null {
  const [step, setStep] = useState(0);
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => setStep((current) => (current + 1) % count), everyMs);
    return () => clearInterval(timer);
  }, [running, count, everyMs]);
  return running ? step : null;
}
