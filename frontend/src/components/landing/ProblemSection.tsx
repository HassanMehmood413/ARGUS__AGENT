import { useEffect, useRef, useState } from "react";
import { BellRing, MoonStar, RotateCcw } from "lucide-react";
import { motion, useInView } from "motion/react";

import { BorderBeam } from "@/components/magicui/border-beam";
import { OwlMark } from "@/components/OwlMark";
import { useReducedMotion } from "@/lib/motion";
import { cn } from "@/lib/utils";

import { ALSO_TONIGHT, TOTALS, WITH_ARGUS, WITHOUT_ARGUS, type TimelineStep } from "./content";

interface Side {
  steps: TimelineStep[];
  /** Milliseconds between two steps: the hand is slow, Argus is not. */
  pace: number;
}

const SLOW: Side = { steps: WITHOUT_ARGUS, pace: 1300 };
const FAST: Side = { steps: WITH_ARGUS, pace: 850 };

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

function Timeline({
  steps,
  shown,
  tone,
}: {
  steps: TimelineStep[];
  shown: number;
  tone: "pain" | "relief";
}) {
  return (
    <ol className="mt-6 space-y-3">
      {steps.map((step, index) => {
        const visible = index < shown;
        return (
          <motion.li
            key={step.time}
            initial={false}
            animate={visible ? { opacity: 1, y: 0 } : { opacity: 0, y: 6 }}
            transition={{ duration: 0.3, ease: "easeOut" }}
            aria-hidden={!visible}
            className="grid grid-cols-[4.75rem_1fr] gap-3 text-sm"
          >
            <span
              className={cn(
                "font-mono tabular-nums",
                tone === "pain" ? "text-red-300" : "text-ecto",
              )}
            >
              {step.time}
            </span>
            <span className="text-foreground/90">
              {step.text}
              {step.command && (
                <code className="mt-1.5 block w-fit rounded-md border border-white/10 bg-black/40 px-2 py-1 font-mono text-xs text-muted-foreground">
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

function Clock({ time, tone }: { time: string; tone: "pain" | "relief" }) {
  return (
    <p
      aria-hidden="true"
      className={cn(
        "font-mono text-3xl font-bold tracking-tight tabular-nums sm:text-5xl",
        tone === "pain" ? "text-red-300" : "text-ecto",
      )}
    >
      {time}
    </p>
  );
}

/**
 * The pain, then the relief (spec R2, the owner's ask: the animation must show
 * exactly which painful problem Argus solves). The same incident, twice: by hand
 * at 3 AM, and with Argus. Both sides start together when the section is seen;
 * the hand is still typing kubectl when Argus is done.
 */
export function ProblemSection() {
  const ref = useRef<HTMLDivElement>(null);
  // Starts when the cards reach the lower quarter of the screen: on a phone they are
  // taller than the screen, so a share of them being visible would never be reached.
  const inView = useInView(ref, { once: true, margin: "0px 0px -25% 0px" });
  const reduced = useReducedMotion();
  const [run, setRun] = useState(0);
  const shown = useRace(inView, run);

  const slowDone = shown.slow >= SLOW.steps.length;
  const fastDone = shown.fast >= FAST.steps.length;
  const slowNow = SLOW.steps[Math.max(shown.slow, 1) - 1]?.time ?? "03:07";
  const fastNow = FAST.steps[Math.max(shown.fast, 1) - 1]?.time ?? "03:07:00";

  return (
    <section id="problem" aria-labelledby="problem-title" className="relative py-24 sm:py-32">
      <div className="mx-auto max-w-6xl px-4 sm:px-6">
        <p className="text-sm font-semibold tracking-widest text-pumpkin uppercase">
          The 3 AM problem
        </p>
        <h2
          id="problem-title"
          className="mt-3 max-w-3xl text-3xl font-bold tracking-tight text-balance sm:text-4xl"
        >
          Most pages at night are known problems with known fixes.
        </h2>
        <p className="mt-5 max-w-3xl text-lg leading-relaxed text-muted-foreground">
          A memory limit that is too small. A release that cannot start. A process that hangs.
          Each has an obvious fix — yet someone still has to wake up, find the cause and type
          it in. Here is the same incident, twice.
        </p>

        <div ref={ref} className="mt-14 grid gap-6 lg:grid-cols-2">
          {/* Without Argus: the pain. */}
          <article
            aria-labelledby="without-title"
            className="relative overflow-hidden rounded-3xl border border-red-400/20 bg-gradient-to-b from-red-950/30 to-card p-6 sm:p-8"
          >
            <BorderBeam size={140} duration={9} colorFrom="#f87171" colorTo="#fb923c" />
            <div className="flex items-start justify-between gap-4">
              <div>
                <h3 id="without-title" className="flex items-center gap-2 text-lg font-semibold">
                  <BellRing aria-hidden="true" className="size-5 text-red-300" />
                  Without Argus
                </h3>
                <p className="mt-1 text-sm text-muted-foreground">You, a laptop, and kubectl.</p>
              </div>
              <Clock time={slowNow} tone="pain" />
            </div>
            <Timeline steps={SLOW.steps} shown={shown.slow} tone="pain" />
            <p
              className={cn(
                "mt-7 border-t border-white/10 pt-5 transition-opacity duration-500",
                slowDone ? "opacity-100" : "opacity-0",
              )}
            >
              <span className="text-3xl font-bold text-red-300 tabular-nums">
                {TOTALS.without.value}
              </span>{" "}
              <span className="font-medium">{TOTALS.without.unit}</span>
              <span className="mt-1 block text-sm text-muted-foreground">
                {TOTALS.without.note}
              </span>
            </p>
          </article>

          {/* With Argus: the relief. */}
          <article
            aria-labelledby="with-title"
            className="relative overflow-hidden rounded-3xl border border-ecto/25 bg-gradient-to-b from-emerald-950/30 to-card p-6 sm:p-8"
          >
            <BorderBeam size={140} duration={6} colorFrom="#4ade80" colorTo="#a78bfa" />
            <div className="flex items-start justify-between gap-4">
              <div>
                <h3 id="with-title" className="flex items-center gap-2 text-lg font-semibold">
                  <OwlMark className="size-5 text-ecto" />
                  With Argus
                </h3>
                <p className="mt-1 text-sm text-muted-foreground">One message, one tap.</p>
              </div>
              <Clock time={fastNow} tone="relief" />
            </div>
            <Timeline steps={FAST.steps} shown={shown.fast} tone="relief" />
            <p
              className={cn(
                "mt-7 border-t border-white/10 pt-5 transition-opacity duration-500",
                fastDone ? "opacity-100" : "opacity-0",
              )}
            >
              <span className="text-3xl font-bold text-ecto tabular-nums">
                {TOTALS.with.value}
              </span>{" "}
              <span className="font-medium">{TOTALS.with.unit}</span>
              <span className="mt-1 block text-sm text-muted-foreground">{TOTALS.with.note}</span>
            </p>
            <div
              className={cn(
                "mt-6 flex gap-3 rounded-2xl border border-ecto/20 bg-ecto/[0.06] p-4 text-sm leading-relaxed transition-opacity duration-700",
                fastDone ? "opacity-100" : "opacity-0",
              )}
            >
              <MoonStar aria-hidden="true" className="mt-0.5 size-5 shrink-0 text-ecto" />
              <p className="text-foreground/90">
                <span className="font-semibold text-ecto">{ALSO_TONIGHT.time} — and you slept.</span>{" "}
                {ALSO_TONIGHT.text}
              </p>
            </div>
          </article>
        </div>

        <div className="mt-8 flex flex-wrap items-center justify-end gap-4">
          {!reduced && (
            <button
              type="button"
              onClick={() => setRun((n) => n + 1)}
              className="inline-flex min-h-11 cursor-pointer items-center gap-2 rounded-full border border-white/15 px-5 text-sm font-medium transition-colors duration-200 hover:bg-white/5"
            >
              <RotateCcw aria-hidden="true" className="size-4" />
              Replay the night
            </button>
          )}
        </div>
      </div>
    </section>
  );
}
