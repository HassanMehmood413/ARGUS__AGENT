import { ArrowRight, Check } from "lucide-react";

import { AnimatedGridPattern } from "@/components/magicui/animated-grid-pattern";
import { AnimatedShinyText } from "@/components/magicui/animated-shiny-text";
import { ShimmerLink } from "@/components/magicui/shimmer-button";
import { CONNECT_PATH, isInstallerSite, isPublicSite, SOURCE_REPO_URL } from "@/lib/site";
import { useMediaQuery } from "@/lib/useMediaQuery";

import { ClusterHero } from "./cluster/ClusterHero";
import { HeroGifWindows } from "./HeroGifWindows";
import { FAILURES, PITCH } from "./content";

const PROMISES = [
  "Open source (MIT)",
  "Dry run by default",
  "Every fix verified",
];

/**
 * The grid fades out from the top centre over an ellipse this big (fractions of the
 * hero's width and height): its mask, and where its squares light up.
 */
const FADE = { width: 0.85, height: 0.7 };
const FADE_MASK = `radial-gradient(${FADE.width * 100}% ${FADE.height * 100}% at 50% 0%, black, transparent)`;

/** How clearly the grid shows at a point of the hero (0 to 1): squares light up only where they can be seen. */
function seenThroughFade(x: number, y: number): number {
  return 1 - Math.hypot((x - 0.5) / FADE.width, y / FADE.height);
}

/** The first screen: the pitch line, what Argus does, and a cluster it keeps serving. */
export function Hero() {
  const publicSite = isPublicSite();
  const installerSite = isInstallerSite();
  // A narrow screen has fewer boxes beside the words, so fewer of them light up.
  const roomy = useMediaQuery("(min-width: 1024px)");
  return (
    <section
      id="top"
      aria-labelledby="pitch"
      className="relative overflow-clip"
    >
      {/* The grid's boxes keep lighting up here and there (the owner's choice):
          quickly, each at its own moment, so the background is always moving,
          faint enough never to compete with the words. */}
      <AnimatedGridPattern
        width={48}
        height={48}
        numSquares={roomy ? 30 : 12}
        maxOpacity={0.18}
        duration={1.2}
        repeatDelay={0.6}
        weight={seenThroughFade}
        style={{ maskImage: FADE_MASK }}
        className="fill-stone-200/40 stroke-stone-200/70 text-signal"
      />
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -top-32 right-0 h-[28rem] w-[40rem] bg-[radial-gradient(closest-side,rgba(234,88,12,0.08),transparent)]"
      />
      <div className="relative mx-auto grid max-w-6xl items-center gap-8 px-4 pt-16 pb-20 sm:px-6 lg:static lg:grid-cols-[0.9fr_1.1fr] lg:gap-12 lg:pt-24 lg:pb-28">
        <div className="relative">
          <p className="inline-flex rounded-full border border-border bg-white px-3.5 py-1 text-sm shadow-[0_1px_2px_rgba(12,10,9,0.05)]">
            <AnimatedShinyText className="inline-flex items-center gap-2 text-muted-foreground">
              <span
                aria-hidden="true"
                className="size-1.5 rounded-full bg-signal"
              />
              {PITCH.badge}
              <span aria-hidden="true" className="hidden sm:inline">
                ·
              </span>
              <span className="hidden sm:inline">{PITCH.category}</span>
            </AnimatedShinyText>
          </p>

          <h1
            id="pitch"
            className="mt-7 text-[2.65rem] leading-[1.04] font-semibold tracking-[-0.035em] text-balance text-foreground sm:text-6xl lg:text-[4.1rem]"
          >
            Your cluster breaks at{" "}
            <span className="font-serif font-normal tracking-normal text-signal-ink italic">
              3&nbsp;AM.
            </span>
            <span className="mt-4 block text-[1.75rem] leading-[1.15] tracking-[-0.03em] text-muted-foreground sm:text-4xl lg:text-[2.6rem]">
              {PITCH.promise}
            </span>
          </h1>

          <p className="mt-6 max-w-xl text-lg leading-relaxed text-muted-foreground">
            {PITCH.summary}
          </p>

          <p className="mt-5 flex flex-wrap items-center gap-x-1.5 gap-y-2 text-sm text-muted-foreground">
            <span>Handles</span>
            {FAILURES.map((failure) => (
              <code
                key={failure}
                className="rounded-md border border-border bg-white px-1.5 py-0.5 font-mono text-[12.5px] text-foreground"
              >
                {failure}
              </code>
            ))}
            <span>and hung processes.</span>
          </p>

          <div className="mt-9 flex flex-wrap items-center gap-3">
            <ShimmerLink
              to={installerSite ? CONNECT_PATH : "/dashboard"}
              background="#0c0a09"
              shimmerColor="#fdba74"
              borderRadius="12px"
              className="min-h-12 gap-2 px-6 text-[15px] font-medium shadow-[0_8px_20px_-10px_rgba(12,10,9,0.6)]"
            >
              {installerSite ? "Connect your cluster" : "Open the dashboard"}
              <ArrowRight aria-hidden="true" className="size-4" />
            </ShimmerLink>
            <a
              href={publicSite ? SOURCE_REPO_URL : "#connect"}
              className="inline-flex min-h-12 items-center rounded-xl border border-border bg-white px-6 text-[15px] font-medium text-foreground transition-colors duration-200 hover:bg-muted"
            >
              {publicSite ? "Source on GitHub" : "Connect your cluster"}
            </a>
          </div>

          <ul className="mt-8 flex flex-wrap gap-x-6 gap-y-2 text-sm text-faint">
            {PROMISES.map((promise) => (
              <li key={promise} className="flex items-center gap-1.5">
                <Check aria-hidden="true" className="size-4 text-signal" />
                {promise}
              </li>
            ))}
          </ul>
        </div>

        <HeroGifWindows />
        <ClusterHero animatedFallback />
      </div>
    </section>
  );
}
