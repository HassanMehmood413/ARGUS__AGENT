import { MotionConfig } from "motion/react";
import { useEffect } from "react";
import { Link, useLocation } from "react-router-dom";

import { BuiltWith } from "@/components/landing/BuiltWith";
import { ConnectSection } from "@/components/landing/ConnectSection";
import { FinalCta, LandingFooter } from "@/components/landing/FinalCta";
import { Hero } from "@/components/landing/Hero";
import { HowItWorks } from "@/components/landing/HowItWorks";
import { IncidentLog } from "@/components/landing/IncidentLog";
import { LandingNav } from "@/components/landing/LandingNav";
import { Numbers } from "@/components/landing/Numbers";
import { ProblemSection } from "@/components/landing/ProblemSection";
import { Safety } from "@/components/landing/Safety";
import { SectionGif } from "@/components/landing/SectionGif";
import { TelegramSection } from "@/components/landing/TelegramSection";
import { hostedClerkKey } from "@/lib/site";

/**
 * The landing page at / (spec phase-5-landing): the story of Argus, in the order a
 * visitor asks the questions. Its own chunk; it needs no backend. It is light, the
 * dashboard dark: `data-page="landing"` switches the page's colour scheme, its
 * background and its focus ring (index.css).
 */
export default function LandingPage() {
  const { hash, key } = useLocation();
  useEffect(() => {
    if (hash === "#connect") {
      document.getElementById("connect")?.scrollIntoView?.({ block: "start" });
    }
  }, [hash, key]);
  return (
    <MotionConfig reducedMotion="user">
      <div
        data-page="landing"
        className="min-h-dvh overflow-x-clip bg-background font-sans text-foreground antialiased"
      >
        <a
          href="#main"
          className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-50 focus:rounded-lg focus:bg-card focus:px-4 focus:py-2"
        >
          Skip to the content
        </a>
        <LandingNav />
        <main id="main">
          <Hero />
          <ProblemSection />
          <Numbers />
          <HowItWorks />
          <TelegramSection />
          <IncidentLog />
          <Safety />
          <BuiltWith />
          {hostedClerkKey() ? (
            <section id="connect" aria-labelledby="hosted-connect-title" className="relative scroll-mt-24 border-t border-border px-4 py-16 sm:px-6 sm:py-24">
              <div className="mx-auto flex max-w-6xl flex-col items-start justify-between gap-5 sm:flex-row sm:items-center">
                <div>
                  <h2 id="hosted-connect-title" className="text-3xl font-semibold tracking-tight">Connect your cluster</h2>
                  <p className="mt-2 text-muted-foreground">Sign in to open your Argus workspace.</p>
                </div>
                <Link to="/dashboard" className="inline-flex min-h-11 items-center rounded-xl bg-foreground px-4 text-sm font-medium text-white hover:bg-stone-800">
                  Open the dashboard
                </Link>
              </div>
              <SectionGif section="connect" className="px-0 sm:px-0" />
            </section>
          ) : <ConnectSection />}
          <FinalCta />
        </main>
        <LandingFooter />
      </div>
    </MotionConfig>
  );
}
