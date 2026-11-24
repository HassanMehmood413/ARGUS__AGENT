import { useEffect, useRef, useState, type RefObject } from "react";
import { ArrowDown, ArrowRight, BellRing, Boxes, Brain, Send, type LucideIcon } from "lucide-react";
import { useInView } from "motion/react";

import { AnimatedBeam } from "@/components/magicui/animated-beam";
import { GridPattern } from "@/components/magicui/grid-pattern";
import { OwlMark } from "@/components/OwlMark";
import { useReducedMotion } from "@/lib/motion";
import { cn } from "@/lib/utils";

import { PARTIES, PIPELINE, type Party } from "./content";

/**
 * The beams' light, in seconds: it crosses a beam in `travel`, rests, and crosses it
 * again, for as long as the diagram is on screen. Each beam starts a `beat` after the
 * one before it; an answer runs back `half` a cycle after its question went out.
 */
const BEAM = { travel: 0.9, rest: 0.35, beat: 0.15, half: 0.625 };

/** Milliseconds each of the five steps stays lit, one after another, round and round. */
export const STEP_MS = 900;

/**
 * Which step is lit: one after another while the steps are on screen, none with
 * reduced motion (then all of them simply stand there, with their arrows).
 */
function useLitStep(running: boolean, count: number): number | null {
  const [step, setStep] = useState(0);
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => setStep((current) => (current + 1) % count), STEP_MS);
    return () => clearInterval(timer);
  }, [running, count]);
  return running ? step : null;
}

/** "01 Detect", or "04 Fix · 05 Verify": the steps a party takes part in. */
function stepsOf(party: Party): string {
  return party.steps.map((n) => `0${n} ${PIPELINE[n - 1]?.name ?? ""}`).join(" · ");
}

/**
 * One party: a tile the beams meet, and its words. Up to a tablet only the title,
 * under the tile; from lg up, the steps, the title and a line, beside the tile and
 * facing away from Argus, so no beam crosses a word.
 */
function PartyNode({
  nodeRef,
  party,
  icon: Icon,
  side,
}: {
  nodeRef: RefObject<HTMLDivElement | null>;
  party: Party;
  icon: LucideIcon;
  side: "left" | "right";
}) {
  return (
    <div className={cn("relative z-10 flex items-center lg:gap-4", side === "left" && "lg:flex-row-reverse")}>
      <div
        ref={nodeRef}
        data-tile=""
        className="grid size-12 shrink-0 place-items-center rounded-2xl border-2 border-signal bg-white text-foreground shadow-[0_14px_30px_-18px_rgba(234,88,12,0.6)] ring-4 ring-paper sm:size-14"
      >
        <Icon aria-hidden="true" className="size-5 sm:size-6" />
      </div>
      <div
        className={cn(
          "absolute top-full left-1/2 mt-2 -translate-x-1/2 text-center whitespace-nowrap",
          "lg:static lg:mt-0 lg:w-52 lg:translate-x-0 lg:whitespace-normal",
          side === "left" ? "lg:text-right" : "lg:text-left",
        )}
      >
        <p className="hidden font-mono text-[11px] text-signal-ink lg:block">{stepsOf(party)}</p>
        <p className="text-xs font-semibold text-foreground sm:text-sm lg:mt-1 lg:text-[15px]">
          {party.title}
        </p>
        <p className="mt-1 hidden text-[13px] leading-snug text-muted-foreground lg:block">
          {party.text}
        </p>
      </div>
    </div>
  );
}

/** From an alert to a verified fix: who talks to whom, then the five steps. */
export function HowItWorks() {
  const container = useRef<HTMLDivElement>(null);
  const alerts = useRef<HTMLDivElement>(null);
  const argus = useRef<HTMLDivElement>(null);
  const model = useRef<HTMLDivElement>(null);
  const you = useRef<HTMLDivElement>(null);
  const cluster = useRef<HTMLDivElement>(null);
  // A light keeps running along every beam, in its direction, while the diagram is
  // on screen (the owner's choice): in from Alertmanager, out to the model, out to
  // you and back, out to Kubernetes and back. Each beam starts a beat after the one
  // before it, so the diagram still reads in the order of the story.
  const onScreen = useInView(container, { amount: 0.3 });
  const reduced = useReducedMotion();
  const steps = useRef<HTMLOListElement>(null);
  const stepsOnScreen = useInView(steps, { amount: 0.4 });
  const litStep = useLitStep(stepsOnScreen && !reduced, PIPELINE.length);

  const beam = {
    containerRef: container,
    pathColor: "#d6d3d1",
    pathOpacity: 1,
    pathWidth: 2,
    lightWidth: 3,
    ease: "linear" as const,
    gradientStartColor: "#ea580c",
    gradientStopColor: "#fdba74",
    duration: BEAM.travel,
    repeatDelay: BEAM.rest,
    repeat: Infinity,
    active: onScreen,
  };

  return (
    <section id="how" aria-labelledby="how-title" className="relative py-24 sm:py-32">
      <div className="mx-auto max-w-6xl px-4 sm:px-6">
        <p className="text-sm font-medium text-signal-ink">How it works</p>
        <h2
          id="how-title"
          className="mt-3 max-w-3xl text-3xl font-semibold tracking-[-0.025em] text-balance text-foreground sm:text-[2.6rem] sm:leading-[1.1]"
        >
          From the alert to a verified fix, on its own.
        </h2>
        <p className="mt-5 max-w-3xl text-lg leading-relaxed text-muted-foreground">
          Alertmanager calls Argus. Argus gathers the evidence, asks the model what is wrong,
          checks the answer against its rules, and fixes the Deployment, or asks you first.
        </p>

        <div
          ref={container}
          role="img"
          aria-label="Alertmanager calls Argus when an app breaks. Argus asks the model for the root cause, asks you in Telegram or Slack before anything major, then patches Kubernetes and checks that the app is healthy again."
          className="relative mt-14 overflow-clip rounded-3xl border border-border bg-paper px-4 pt-12 pb-16 sm:px-10 lg:px-14 lg:py-16"
        >
          <GridPattern
            width={32}
            height={32}
            className="fill-transparent stroke-stone-200/80 [mask-image:radial-gradient(65%_75%_at_50%_50%,black,transparent)]"
          />

          <div className="relative grid grid-cols-[1fr_auto_1fr] items-center gap-x-3 sm:gap-x-8">
            <div className="justify-self-center lg:justify-self-start">
              <PartyNode nodeRef={alerts} party={PARTIES.alerts} icon={BellRing} side="left" />
            </div>

            <div className="relative z-10">
              <div
                ref={argus}
                data-tile=""
                className="grid size-16 place-items-center rounded-2xl border-2 border-signal bg-foreground shadow-[0_18px_40px_-18px_rgba(234,88,12,0.55)] ring-8 ring-paper sm:size-20 lg:size-24 lg:rounded-3xl"
              >
                <OwlMark eyes="#fb923c" strokeWidth={1.5} className="size-9 text-white sm:size-11 lg:size-12" />
              </div>
              <p className="absolute top-full left-1/2 mt-3 -translate-x-1/2 text-xs font-semibold whitespace-nowrap text-foreground sm:text-sm">
                Argus
              </p>
            </div>

            <div className="flex flex-col items-center gap-14 justify-self-center sm:gap-16 lg:items-start lg:gap-12 lg:justify-self-end">
              <PartyNode nodeRef={model} party={PARTIES.model} icon={Brain} side="right" />
              <PartyNode nodeRef={you} party={PARTIES.you} icon={Send} side="right" />
              <PartyNode nodeRef={cluster} party={PARTIES.cluster} icon={Boxes} side="right" />
            </div>
          </div>

          {/* The story, in order: the alert, the diagnosis, the question and its answer,
              the fix and its check. An answer starts half a cycle after its question. */}
          <AnimatedBeam {...beam} fromRef={alerts} toRef={argus} />
          <AnimatedBeam {...beam} fromRef={argus} toRef={model} delay={BEAM.beat} />
          <AnimatedBeam {...beam} fromRef={argus} toRef={you} delay={BEAM.beat * 2} />
          <AnimatedBeam {...beam} fromRef={argus} toRef={you} reverse delay={BEAM.beat * 2 + BEAM.half} />
          <AnimatedBeam {...beam} fromRef={argus} toRef={cluster} delay={BEAM.beat * 3} />
          <AnimatedBeam {...beam} fromRef={argus} toRef={cluster} reverse delay={BEAM.beat * 3 + BEAM.half} />
        </div>

        {/* The five steps in order, an arrow between each two (the owner's choice).
            While they are on screen they light up one after another, round and round:
            the card's orange outline fades in, the card lifts, and the arrow after it
            points on. Only opacity and movement change, which the browser does on the
            GPU. */}
        <ol ref={steps} className="mt-14 grid gap-8 lg:grid-cols-5">
          {PIPELINE.map((step, index) => {
            const lit = litStep === index;
            return (
              <li key={step.name} data-lit={lit ? "" : undefined} className="relative">
                <div
                  className={cn(
                    "relative h-full rounded-2xl border border-border bg-card p-5 transition-[transform,border-color] duration-300 ease-out hover:border-stone-300",
                    lit && "-translate-y-1",
                  )}
                >
                  <span
                    aria-hidden="true"
                    className={cn(
                      "pointer-events-none absolute -inset-px rounded-2xl border-2 border-signal shadow-[0_14px_30px_-18px_rgba(234,88,12,0.6)] transition-opacity duration-300",
                      lit ? "opacity-100" : "opacity-0",
                    )}
                  />
                  <span className="font-mono text-xs text-signal-ink">0{index + 1}</span>
                  <h3 className="mt-2 font-semibold text-foreground">{step.name}</h3>
                  <p className="mt-2 text-sm leading-relaxed text-muted-foreground">{step.text}</p>
                </div>
                {index < PIPELINE.length - 1 && (
                  <span
                    aria-hidden="true"
                    data-arrow=""
                    className="absolute top-full left-1/2 grid size-8 -translate-x-1/2 place-items-center lg:top-1/2 lg:left-full lg:-translate-x-0 lg:-translate-y-1/2"
                  >
                    <ArrowDown
                      className={cn(
                        "size-4 transition-[color,transform] duration-300 lg:hidden",
                        lit ? "translate-y-0.5 text-signal" : "text-stone-300",
                      )}
                    />
                    <ArrowRight
                      className={cn(
                        "hidden size-4 transition-[color,transform] duration-300 lg:block",
                        lit ? "translate-x-0.5 text-signal" : "text-stone-300",
                      )}
                    />
                  </span>
                )}
              </li>
            );
          })}
        </ol>
      </div>
    </section>
  );
}
