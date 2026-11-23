import { useRef, type ReactNode, type RefObject } from "react";
import { Activity, Boxes, BrainCircuit, Send } from "lucide-react";

import { AnimatedBeam } from "@/components/magicui/animated-beam";
import { OwlMark } from "@/components/OwlMark";
import { cn } from "@/lib/utils";

import { PIPELINE } from "./content";

function Node({
  nodeRef,
  label,
  children,
  big = false,
}: {
  nodeRef: RefObject<HTMLDivElement | null>;
  label: string;
  children: ReactNode;
  big?: boolean;
}) {
  return (
    <div className="flex flex-col items-center gap-2 text-center">
      <div
        ref={nodeRef}
        className={cn(
          "z-10 grid place-items-center rounded-full border border-white/10 bg-card shadow-[0_0_30px_-12px_rgba(167,139,250,0.6)]",
          big ? "size-20 border-spectral/40 sm:size-24" : "size-14 sm:size-16",
        )}
      >
        {children}
      </div>
      <span className="max-w-[8rem] text-xs leading-tight text-muted-foreground sm:text-sm">
        {label}
      </span>
    </div>
  );
}

/** From an alert to a verified fix: who talks to whom, then the five steps. */
export function HowItWorks() {
  const container = useRef<HTMLDivElement>(null);
  const alerts = useRef<HTMLDivElement>(null);
  const argus = useRef<HTMLDivElement>(null);
  const model = useRef<HTMLDivElement>(null);
  const cluster = useRef<HTMLDivElement>(null);
  const chat = useRef<HTMLDivElement>(null);

  return (
    <section id="how" aria-labelledby="how-title" className="relative py-24 sm:py-32">
      <div className="mx-auto max-w-6xl px-4 sm:px-6">
        <p className="text-sm font-semibold tracking-widest text-spectral uppercase">How it works</p>
        <h2
          id="how-title"
          className="mt-3 max-w-3xl text-3xl font-bold tracking-tight text-balance sm:text-4xl"
        >
          From the alert to a verified fix, on its own.
        </h2>
        <p className="mt-5 max-w-3xl text-lg leading-relaxed text-muted-foreground">
          Alertmanager calls Argus. Argus gathers the evidence, asks the model what is wrong,
          checks the answer against its rules, and fixes the Deployment — or asks you first.
        </p>

        <div
          ref={container}
          className="relative mx-auto mt-14 flex max-w-3xl items-center justify-between gap-4 rounded-3xl border border-white/5 bg-card/40 px-4 py-12 sm:px-10"
          role="img"
          aria-label="Alertmanager sends an alert to Argus; Argus asks the model, patches Kubernetes, and talks to you in Telegram or Slack."
        >
          <Node nodeRef={alerts} label="Prometheus & Alertmanager">
            <Activity aria-hidden="true" className="size-6 text-pumpkin" />
          </Node>
          <div className="flex flex-col items-center gap-10">
            <Node nodeRef={model} label="The model, checked by guardrails">
              <BrainCircuit aria-hidden="true" className="size-6 text-[#f0abfc]" />
            </Node>
            <Node nodeRef={argus} label="Argus" big>
              <OwlMark eyes="#fb923c" strokeWidth={1.5} className="size-9 text-spectral sm:size-10" />
            </Node>
          </div>
          <div className="flex flex-col items-center gap-10">
            <Node nodeRef={cluster} label="Kubernetes">
              <Boxes aria-hidden="true" className="size-6 text-[#7dd3fc]" />
            </Node>
            <Node nodeRef={chat} label="You, in Telegram or Slack">
              <Send aria-hidden="true" className="size-6 text-ecto" />
            </Node>
          </div>

          <AnimatedBeam
            containerRef={container}
            pathColor="#a78bfa"
            pathOpacity={0.28}
            fromRef={alerts}
            toRef={argus}
            curvature={-40}
            gradientStartColor="#fb923c"
            gradientStopColor="#a78bfa"
          />
          <AnimatedBeam
            containerRef={container}
            pathColor="#a78bfa"
            pathOpacity={0.28}
            fromRef={argus}
            toRef={model}
            duration={3}
            gradientStartColor="#a78bfa"
            gradientStopColor="#f0abfc"
          />
          <AnimatedBeam
            containerRef={container}
            pathColor="#a78bfa"
            pathOpacity={0.28}
            fromRef={argus}
            toRef={cluster}
            curvature={40}
            delay={1}
            gradientStartColor="#a78bfa"
            gradientStopColor="#7dd3fc"
          />
          <AnimatedBeam
            containerRef={container}
            pathColor="#a78bfa"
            pathOpacity={0.28}
            fromRef={argus}
            toRef={chat}
            delay={2}
            gradientStartColor="#a78bfa"
            gradientStopColor="#4ade80"
          />
          <AnimatedBeam
            containerRef={container}
            pathColor="#a78bfa"
            pathOpacity={0.28}
            fromRef={argus}
            toRef={chat}
            reverse
            delay={4}
            gradientStartColor="#4ade80"
            gradientStopColor="#a78bfa"
          />
        </div>

        <ol className="mt-14 grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
          {PIPELINE.map((step, index) => (
            <li
              key={step.name}
              className="rounded-2xl border border-white/5 bg-card/60 p-5 transition-colors duration-200 hover:border-spectral/30"
            >
              <span className="font-mono text-xs text-spectral">0{index + 1}</span>
              <h3 className="mt-2 font-semibold">{step.name}</h3>
              <p className="mt-2 text-sm leading-relaxed text-muted-foreground">{step.text}</p>
            </li>
          ))}
        </ol>
      </div>
    </section>
  );
}
