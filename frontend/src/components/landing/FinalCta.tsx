import { ArrowRight, Code } from "lucide-react";

import { GridPattern } from "@/components/magicui/grid-pattern";
import { ShimmerLink } from "@/components/magicui/shimmer-button";
import { OwlMark } from "@/components/OwlMark";
import { CONNECT_PATH, hostedClerkKey, isInstallerSite, SOURCE_REPO_URL } from "@/lib/site";

import { SectionGif } from "./SectionGif";

/** The last word, in ink: what to do now. */
export function FinalCta() {
  const installerSite = isInstallerSite();
  const description = hostedClerkKey() ? "Open your workspace to see connected clusters, incidents and verified fixes."
    : installerSite ? "Download your install file and open Argus’s dashboard in your own cluster."
    : "Open the dashboard and watch it investigate, fix and verify, or read every line of how it does it.";
  return (
    <section
      aria-labelledby="cta-title"
      className="relative isolate overflow-clip bg-foreground py-24 text-white sm:py-32"
    >
      <GridPattern
        width={48}
        height={48}
        className="fill-transparent stroke-white/[0.07] [mask-image:radial-gradient(60%_80%_at_50%_100%,black,transparent)]"
      />
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-x-0 -bottom-48 mx-auto h-96 max-w-3xl bg-[radial-gradient(closest-side,rgba(234,88,12,0.30),transparent)]"
      />
      <div className="relative mx-auto max-w-3xl px-4 text-center sm:px-6">
        <span className="mx-auto grid size-14 place-items-center rounded-2xl bg-white/[0.06] ring-1 ring-white/10">
          <OwlMark eyes="#fb923c" strokeWidth={1.5} className="size-8 text-white" />
        </span>
        <h2
          id="cta-title"
          className="mt-7 text-4xl font-semibold tracking-[-0.03em] text-balance sm:text-6xl"
        >
          Let Argus take{" "}
          <span className="font-serif font-normal tracking-normal text-orange-400 italic">
            the first call.
          </span>
        </h2>
        <p className="mx-auto mt-5 max-w-xl text-lg leading-relaxed text-stone-300">
          {description}
        </p>
        <div className="mt-10 flex flex-wrap items-center justify-center gap-3">
          <ShimmerLink
            to={installerSite ? CONNECT_PATH : "/dashboard"}
            background="#ffffff"
            shimmerColor="#ea580c"
            borderRadius="12px"
            className="min-h-12 gap-2 border-white px-6 text-[15px] font-medium text-foreground"
          >
            {installerSite ? "Connect your cluster" : "Open the dashboard"}
            <ArrowRight aria-hidden="true" className="size-4" />
          </ShimmerLink>
          <a
            href={SOURCE_REPO_URL}
            target="_blank"
            rel="noreferrer"
            className="inline-flex min-h-12 items-center gap-2 rounded-xl border border-white/15 px-6 text-[15px] font-medium text-white transition-colors duration-200 hover:border-white/30 hover:bg-white/[0.06]"
          >
            <Code aria-hidden="true" className="size-4" />
            Source on GitHub
          </a>
        </div>
      </div>
      <SectionGif section="cta" />
    </section>
  );
}

/** Who and what, in one line, under the last word. */
export function LandingFooter() {
  return (
    <footer className="border-t border-white/10 bg-foreground">
      <div className="mx-auto flex max-w-6xl flex-col items-center justify-between gap-3 px-4 py-8 text-sm text-stone-400 sm:flex-row sm:px-6">
        <p className="flex items-center gap-2">
          <OwlMark eyes="#fb923c" className="size-4 text-white" />
          Argus Agent · built for Kiroween 2026
        </p>
        <p>
          MIT License ·{" "}
          <a
            href={SOURCE_REPO_URL}
            target="_blank"
            rel="noreferrer"
            className="underline-offset-4 transition-colors duration-200 hover:text-white hover:underline"
          >
            GitHub
          </a>
        </p>
      </div>
    </footer>
  );
}
