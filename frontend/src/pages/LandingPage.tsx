import { MotionConfig } from "motion/react";
import { useEffect } from "react";
import { useLocation } from "react-router-dom";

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
import { TelegramSection } from "@/components/landing/TelegramSection";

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
          <ConnectSection />
          <FinalCta />
        </main>
        <LandingFooter />
      </div>
    </MotionConfig>
  );
}
