import { ArrowRight, Sparkles } from "lucide-react";

import { AnimatedShinyText } from "@/components/magicui/animated-shiny-text";
import { AuroraText } from "@/components/magicui/aurora-text";
import { Particles } from "@/components/magicui/particles";
import { ShimmerLink } from "@/components/magicui/shimmer-button";
import { WordRotate } from "@/components/magicui/word-rotate";

import { FAILURES, PITCH } from "./content";
import { TelegramPhone } from "./TelegramPhone";

/** The first screen: the pitch line, what Argus does, and the conversation it has. */
export function Hero() {
  return (
    <section id="top" aria-labelledby="pitch" className="relative overflow-hidden">
      {/* The night: two soft glows, a faint dot grid, and drifting dust. */}
      <div aria-hidden="true" className="pointer-events-none absolute inset-0">
        <div className="absolute -top-40 left-1/4 size-[36rem] rounded-full bg-spectral-deep/20 blur-[120px]" />
        <div className="absolute top-1/3 -right-40 size-[28rem] rounded-full bg-pumpkin/10 blur-[120px]" />
        <div className="absolute inset-0 bg-[radial-gradient(circle,rgba(255,255,255,0.07)_1px,transparent_1px)] [background-size:24px_24px] [mask-image:radial-gradient(ellipse_at_center,black_30%,transparent_75%)]" />
      </div>
      <Particles
        className="absolute inset-0"
        quantity={90}
        ease={70}
        staticity={40}
        color="#c4b5fd"
      />

      <div className="relative mx-auto grid max-w-6xl items-center gap-14 px-4 pt-14 pb-20 sm:px-6 lg:grid-cols-[1.2fr_0.8fr] lg:pt-24 lg:pb-28">
        <div>
          <p className="inline-flex rounded-full border border-white/10 bg-white/[0.04] px-4 py-1.5 text-sm">
            <AnimatedShinyText className="inline-flex items-center gap-2 text-muted-foreground">
              <Sparkles aria-hidden="true" className="size-4 text-pumpkin" />
              {PITCH.badge}
            </AnimatedShinyText>
          </p>

          <h1
            id="pitch"
            className="mt-7 text-4xl leading-[1.08] font-extrabold tracking-tight text-balance sm:text-5xl lg:text-6xl"
          >
            <span className="block text-foreground">{PITCH.problem}</span>
            <AuroraText
              className="mt-2 block"
              colors={["#a78bfa", "#fb923c", "#f0abfc", "#4ade80", "#a78bfa"]}
              speed={0.8}
            >
              {PITCH.promise}
            </AuroraText>
          </h1>

          <p className="mt-6 max-w-xl text-lg leading-relaxed text-muted-foreground">
            {PITCH.summary}
          </p>

          <p className="mt-5 flex flex-wrap items-center gap-x-2 text-sm text-muted-foreground">
            <span>Knows</span>
            <WordRotate
              words={FAILURES}
              className="rounded-md bg-pumpkin/10 px-2 py-0.5 font-mono text-pumpkin"
            />
            <span>— and says exactly what it did.</span>
          </p>

          <div className="mt-9 flex flex-wrap items-center gap-4">
            <ShimmerLink
              to="/dashboard"
              background="linear-gradient(135deg, #7c3aed 0%, #4c1d95 100%)"
              shimmerColor="#fde68a"
              className="min-h-12 gap-2 px-7 text-base font-semibold shadow-[0_0_40px_-8px_rgba(124,58,237,0.7)]"
            >
              Open the dashboard
              <ArrowRight aria-hidden="true" className="size-4" />
            </ShimmerLink>
            <a
              href="#problem"
              className="inline-flex min-h-12 items-center rounded-full border border-white/15 px-6 text-base font-medium text-foreground transition-colors duration-200 hover:border-white/30 hover:bg-white/5"
            >
              See the 3 AM problem
            </a>
          </div>
        </div>

        <TelegramPhone />
      </div>
    </section>
  );
}
