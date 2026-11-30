import { useAuth } from "@clerk/react";
import { MotionConfig } from "motion/react";
import { useEffect, useState } from "react";
import { useLocation } from "react-router-dom";

import { HostedInstallDownload, HostedInstallerForm } from "@/components/HostedInstaller";
import type { HostedInstallFile } from "@/components/HostedInstaller";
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

function HostedConnectForm() {
  const [file, setFile] = useState<HostedInstallFile | null>(null);
  return (
    <div className="grid min-w-0 gap-4">
      <div className="min-w-0 rounded-2xl border border-border bg-card p-4 sm:p-6">
        <HostedInstallerForm resumeAfterSignIn onCreated={(_, prepared) => setFile(prepared)} />
      </div>
      {file && <HostedInstallDownload file={file} />}
    </div>
  );
}

function HostedConnectSection() {
  const { sessionId } = useAuth();
  return (
    <section id="connect" aria-labelledby="hosted-connect-title" className="relative scroll-mt-24 border-t border-border bg-paper px-4 py-16 sm:px-6 sm:py-24">
      <div className="mx-auto grid max-w-6xl items-start gap-6 lg:grid-cols-[minmax(0,0.75fr)_minmax(0,1.25fr)] lg:gap-12">
        <div>
          <h2 id="hosted-connect-title" className="text-3xl font-semibold tracking-tight sm:text-4xl">Connect your cluster</h2>
          <p className="mt-3 max-w-md text-muted-foreground">Choose what Argus watches and where it sends updates. Sign in when you’re ready to download the install file for your workspace.</p>
        </div>
        <HostedConnectForm key={sessionId ?? "guest"} />
      </div>
      <SectionGif section="connect" className="px-0 sm:px-0" />
    </section>
  );
}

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
          {hostedClerkKey() ? <HostedConnectSection /> : <ConnectSection />}
          <FinalCta />
        </main>
        <LandingFooter />
      </div>
    </MotionConfig>
  );
}
