import { ArrowRight, Code } from "lucide-react";

import { Particles } from "@/components/magicui/particles";
import { OwlMark } from "@/components/OwlMark";
import { ShimmerLink } from "@/components/magicui/shimmer-button";

const SOURCE = "https://github.com/devtayyabsajjad/Argus-Agent";

/** The last word: what to do now. */
export function FinalCta() {
  return (
    <section aria-labelledby="cta-title" className="relative overflow-hidden py-28 sm:py-36">
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-x-0 bottom-0 mx-auto h-80 max-w-3xl rounded-full bg-spectral-deep/25 blur-[120px]"
      />
      <Particles className="absolute inset-0" quantity={50} ease={80} color="#fdba74" />
      <div className="relative mx-auto max-w-3xl px-4 text-center sm:px-6">
        <OwlMark eyes="#fb923c" strokeWidth={1.5} className="mx-auto size-14 text-spectral" />
        <h2
          id="cta-title"
          className="mt-6 text-4xl font-extrabold tracking-tight text-balance sm:text-5xl"
        >
          Sleep through the night.
        </h2>
        <p className="mt-5 text-lg leading-relaxed text-muted-foreground">
          Let Argus take the first call. Open the dashboard and watch it investigate, fix and
          verify — or read every line of how it does it.
        </p>
        <div className="mt-10 flex flex-wrap items-center justify-center gap-4">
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
            href={SOURCE}
            target="_blank"
            rel="noreferrer"
            className="inline-flex min-h-12 items-center gap-2 rounded-full border border-white/15 px-6 text-base font-medium transition-colors duration-200 hover:border-white/30 hover:bg-white/5"
          >
            <Code aria-hidden="true" className="size-4" />
            Source on GitHub
          </a>
        </div>
      </div>
    </section>
  );
}

/** Who and what, in one line. */
export function LandingFooter() {
  return (
    <footer className="border-t border-white/5">
      <div className="mx-auto flex max-w-6xl flex-col items-center justify-between gap-3 px-4 py-8 text-sm text-muted-foreground sm:flex-row sm:px-6">
        <p className="flex items-center gap-2">
          <OwlMark className="size-4 text-spectral" />
          Argus Agent · built for Kiroween 2026
        </p>
        <p>
          MIT License ·{" "}
          <a href={SOURCE} target="_blank" rel="noreferrer" className="underline-offset-4 hover:underline">
            GitHub
          </a>
        </p>
      </div>
    </footer>
  );
}
