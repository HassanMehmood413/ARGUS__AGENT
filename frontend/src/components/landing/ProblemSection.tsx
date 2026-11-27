import { useEffect, useRef, useState } from "react";
import { BellOff, BellRing } from "lucide-react";
import { motion, useInView } from "motion/react";

import { OwlMark } from "@/components/OwlMark";
import { useReducedMotion } from "@/lib/motion";
import { cn } from "@/lib/utils";

import { MEANWHILE, WITH_ARGUS, WITHOUT_ARGUS, YOUR_PART, type TimelineStep } from "./content";
import { SectionGif } from "./SectionGif";

interface Side {
  steps: TimelineStep[];
  /** Milliseconds between two steps: the hand is slow, Argus is not. */
  pace: number;
}

const SLOW: Side = { steps: WITHOUT_ARGUS, pace: 1300 };
const FAST: Side = { steps: WITH_ARGUS, pace: 850 };
/** Milliseconds both endings stay on screen before the race starts again. */
const REPLAY_AFTER = 5500;

type Tone = "pain" | "relief";

/** How many steps of each side are shown; both start when the section is seen. */
function useRace(start: boolean, run: number) {
  const reduced = useReducedMotion();
  const [shown, setShown] = useState({ slow: 0, fast: 0 });

  useEffect(() => {
    if (reduced || !start) return;
    setShown({ slow: 1, fast: 1 });
    const timers = [
      ...SLOW.steps.slice(1).map((_, i) =>
        setTimeout(() => setShown((s) => ({ ...s, slow: i + 2 })), SLOW.pace * (i + 1)),
      ),
      ...FAST.steps.slice(1).map((_, i) =>
        setTimeout(() => setShown((s) => ({ ...s, fast: i + 2 })), FAST.pace * (i + 1)),
      ),
    ];
    return () => timers.forEach(clearTimeout);
  }, [start, run, reduced]);

  return reduced ? { slow: SLOW.steps.length, fast: FAST.steps.length } : shown;
}

function Timeline({ steps, shown, tone }: { steps: TimelineStep[]; shown: number; tone: Tone }) {
  return (
    <ol className="mt-6 space-y-3">
      {steps.map((step, index) => {
        const visible = index < shown;
        return (
          <motion.li
            key={step.at}
            initial={false}
            animate={visible ? { opacity: 1, y: 0 } : { opacity: 0, y: 6 }}
            transition={{ duration: 0.3, ease: "easeOut" }}
            aria-hidden={!visible}
            className="grid grid-cols-[3.75rem_1fr] gap-x-3 text-sm"
          >
            <span
              className={cn(
                "font-medium whitespace-nowrap tabular-nums",
                tone === "pain" ? "text-faint" : "text-signal-ink",
              )}
            >
              {step.at}
            </span>
            <span className="text-foreground/85">
              {step.text}
              {step.command && (
                <code className="mt-1.5 block w-fit rounded-md border border-border bg-muted px-2 py-1 font-mono text-xs text-muted-foreground">
                  $ {step.command}
                </code>
              )}
            </span>
          </motion.li>
        );
      })}
    </ol>
  );
}

/** The time spent so far, as a stopwatch: it runs as the steps appear. */
function Clock({ at, tone }: { at: string; tone: Tone }) {
  const [value = at, unit = ""] = at.split(" ");
  return (
    <div aria-hidden="true" className="shrink-0 text-right">
      <p className="text-xs text-faint">time spent</p>
      <p
        className={cn(
          "mt-1 font-semibold tracking-[-0.03em] whitespace-nowrap tabular-nums",
          tone === "pain" ? "text-foreground" : "text-signal",
        )}
      >
        <span className="text-4xl sm:text-5xl">{value}</span>
        <span className="ml-1 text-lg sm:text-xl">{unit}</span>
      </p>
    </div>
  );
}

function Ending({ share, note, done, tone }: { share: string; note: string; done: boolean; tone: Tone }) {
  return (
    <div
      className={cn(
        "mt-7 border-t border-border pt-5 transition-opacity duration-500",
        done ? "opacity-100" : "opacity-0",
      )}
    >
      <p className="text-sm text-muted-foreground">Your part</p>
      <p
        className={cn(
          "mt-1 text-2xl font-semibold tracking-tight",
          tone === "pain" ? "text-foreground" : "text-signal-ink",
        )}
      >
        {share}
      </p>
      <p className="mt-1 text-sm text-muted-foreground">{note}</p>
    </div>
  );
}

/**
 * The pain, then the relief (spec R2.4, the owner's ask: the animation must show
 * exactly which painful problem Argus solves). The same incident, twice: by hand,
 * and with Argus. Both sides start together when the section is seen; the hand is
 * still typing kubectl when Argus is done. Any hour: 3 AM is only the pitch line's
 * example. It plays again by itself after a pause (the owner asked for it to keep
 * running instead of a replay button), and only while it is on the screen.
 */
export function ProblemSection() {
  const ref = useRef<HTMLDivElement>(null);
  // Starts when the cards reach the lower quarter of the screen: on a phone they are
  // taller than the screen, so a share of them being visible would never be reached.
  const inView = useInView(ref, { once: true, margin: "0px 0px -25% 0px" });
  const onScreen = useInView(ref, { amount: 0.1 });
  const reduced = useReducedMotion();
  const [run, setRun] = useState(0);
  const shown = useRace(inView, run);

  const slowDone = shown.slow >= SLOW.steps.length;
  const fastDone = shown.fast >= FAST.steps.length;

  // Both sides finished: let the endings be read, then run the race again.
  useEffect(() => {
    if (reduced || !slowDone || !fastDone || !onScreen) return;
    const again = setTimeout(() => setRun((n) => n + 1), REPLAY_AFTER);
    return () => clearTimeout(again);
  }, [reduced, slowDone, fastDone, onScreen]);
  const slowAt = SLOW.steps[Math.max(shown.slow, 1) - 1]?.at ?? "0 min";
  const fastAt = FAST.steps[Math.max(shown.fast, 1) - 1]?.at ?? "0 s";

  return (
    <section
      id="problem"
      aria-labelledby="problem-title"
      className="relative border-y border-border bg-paper py-24 sm:py-32"
    >
      <div className="mx-auto max-w-6xl px-4 sm:px-6">
        <p className="text-sm font-medium text-signal-ink">The problem</p>
        <h2
          id="problem-title"
          className="mt-3 max-w-3xl text-3xl font-semibold tracking-[-0.025em] text-balance text-foreground sm:text-[2.6rem] sm:leading-[1.1]"
        >
          Most incidents are known problems with known fixes.
        </h2>
        <p className="mt-5 max-w-3xl text-lg leading-relaxed text-muted-foreground">
          A memory limit that is too small. A release that cannot start. A process that hangs.
          Each has an obvious fix, yet someone still has to drop everything, find the cause and
          type it in, at 3 AM or in the middle of a meeting. Here is the same incident, twice.
        </p>
        <SectionGif section="problem" className="px-0 sm:px-0" />

        <div ref={ref} className="mt-14 grid gap-6 lg:grid-cols-2">
          {/* Without Argus: the pain. */}
          <article
            aria-labelledby="without-title"
            className="relative overflow-hidden rounded-2xl border border-border bg-card p-6 shadow-[0_1px_2px_rgba(12,10,9,0.04)] sm:p-8"
          >
            <div className="flex items-start justify-between gap-4">
              <div>
                <h3
                  id="without-title"
                  className="flex items-center gap-2 text-lg font-semibold text-foreground"
                >
                  <BellRing aria-hidden="true" className="size-5 text-faint" />
                  Without Argus
                </h3>
                <p className="mt-1 text-sm text-muted-foreground">You, a laptop, and kubectl.</p>
              </div>
              <Clock at={slowAt} tone="pain" />
            </div>
            <Timeline steps={SLOW.steps} shown={shown.slow} tone="pain" />
            <Ending {...YOUR_PART.without} done={slowDone} tone="pain" />
          </article>

          {/* With Argus: the relief. */}
          <article
            aria-labelledby="with-title"
            className="relative overflow-hidden rounded-2xl border border-orange-200 bg-card p-6 shadow-[0_20px_40px_-28px_rgba(234,88,12,0.45)] sm:p-8"
          >
            <div aria-hidden="true" className="absolute inset-x-0 top-0 h-1 bg-signal" />
            <div className="flex items-start justify-between gap-4">
              <div>
                <h3
                  id="with-title"
                  className="flex items-center gap-2 text-lg font-semibold text-foreground"
                >
                  <OwlMark eyes="#ea580c" className="size-5 text-foreground" />
                  With Argus
                </h3>
                <p className="mt-1 text-sm text-muted-foreground">One message, one tap.</p>
              </div>
              <Clock at={fastAt} tone="relief" />
            </div>
            <Timeline steps={FAST.steps} shown={shown.fast} tone="relief" />
            <Ending {...YOUR_PART.with} done={fastDone} tone="relief" />
            <div
              className={cn(
                "mt-6 flex gap-3 rounded-xl border border-orange-200 bg-signal-soft p-4 text-sm leading-relaxed transition-opacity duration-700",
                fastDone ? "opacity-100" : "opacity-0",
              )}
            >
              <BellOff aria-hidden="true" className="mt-0.5 size-5 shrink-0 text-signal-ink" />
              <p className="text-foreground/85">
                <span className="font-semibold text-foreground">{MEANWHILE.title}</span>{" "}
                {MEANWHILE.text}
              </p>
            </div>
          </article>
        </div>
      </div>
    </section>
  );
}
