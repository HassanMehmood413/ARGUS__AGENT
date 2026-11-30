import { SignIn, SignUp, UserButton, useAuth } from "@clerk/react";
import { ArrowLeft } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { type ReactNode, useEffect, useState } from "react";
import { Link, Navigate, Route, Routes, useMatch, useOutlet, useSearchParams } from "react-router-dom";

import { OwlMark } from "@/components/OwlMark";
import { ClusterHero } from "@/components/landing/cluster/ClusterHero";
import { AnimatedGridPattern } from "@/components/magicui/animated-grid-pattern";
import { useReducedMotion } from "@/lib/motion";
import { useMediaQuery } from "@/lib/useMediaQuery";
import { usePageTitle } from "@/lib/usePageTitle";
import { CONNECT_PATH, CONNECT_SIGN_IN_PATH } from "@/lib/site";
import HostedClusters from "./HostedClusters";

function accountGridWeight(x: number, y: number): number {
  return Math.max(0, 1 - Math.hypot((x - 0.24) / 0.76, y / 0.8));
}

const accountCardOpen = "inset(-20% -4rem -20% -4rem)";
const accountCardClosed = "inset(50% -4rem 50% -4rem)";
const accountCardStyle = "account-card rounded-3xl p-5 sm:p-9";

const accountAppearance = {
  options: {
    elevation: "flush" as const,
    logoPlacement: "none" as const,
    unsafe_disableDevelopmentModeWarnings: true,
  },
  variables: {
    colorPrimary: "#0c0a09",
    colorForeground: "#0c0a09",
    colorBackground: "#ffffff",
    colorInput: "#ffffff",
    colorInputForeground: "#0c0a09",
    colorRing: "#c2410c",
    fontFamily: "var(--font-sans)",
    borderRadius: "0.75rem",
  },
  elements: {
    rootBox: { width: "100%", minWidth: 0 },
    cardBox: { width: "100%", maxWidth: "100%", minWidth: 0 },
    card: { width: "100%", maxWidth: "100%", minWidth: 0, backgroundColor: "transparent" },
    headerTitle: { fontSize: "1.5rem", fontWeight: 650, letterSpacing: "-0.035em" },
    formButtonPrimary: { minHeight: "2.75rem" },
    formFieldInput: { minHeight: "2.75rem" },
    socialButtonsBlockButton: { minHeight: "2.75rem" },
    footerActionLink: { color: "#c2410c", fontWeight: 500 },
  },
};

function HostedFrame({ children, account = false }: { children: ReactNode; account?: boolean }) {
  return (
    <div data-theme="night" className="min-h-dvh bg-background text-foreground">
      <header className="border-b border-border">
        <div className="mx-auto flex min-h-16 max-w-6xl items-center justify-between gap-4 px-4 sm:px-6">
          <Link to="/" className="inline-flex min-h-11 items-center gap-2 font-semibold">
            <OwlMark className="size-6" eyes="var(--color-signal)" /> Argus Agent
          </Link>
          {account && <UserButton />}
        </div>
      </header>
      {children}
    </div>
  );
}

function AccountLayout() {
  const { isLoaded, isSignedIn } = useAuth();
  const showCluster = useMediaQuery("(min-width: 1024px)");
  const reducedMotion = useReducedMotion();
  const signUp = useMatch("/sign-up");
  const [params] = useSearchParams();
  const connecting = params.get("continue") === "connect";
  const form = useOutlet();
  const title = signUp ? "Create your Argus account" : "Sign in to Argus";
  usePageTitle(title);
  if (isLoaded && isSignedIn) return <Navigate to={connecting ? CONNECT_PATH : "/dashboard"} replace />;
  return (
    <div data-page="landing" className="min-h-dvh bg-stone-50 font-sans text-foreground antialiased">
      <header className="relative z-10 border-b border-border/80 bg-white/90">
        <nav aria-label="Main" className="mx-auto flex min-h-[4.25rem] max-w-6xl items-center justify-between gap-3 px-4 sm:px-6">
          <Link to="/" className="inline-flex min-h-11 items-center gap-2 font-semibold tracking-tight">
            <OwlMark className="size-6" eyes="var(--color-signal)" /> Argus Agent
          </Link>
          <Link to={connecting ? CONNECT_PATH : "/"} className="inline-flex min-h-11 items-center gap-2 text-sm text-muted-foreground hover:text-signal-ink">
            <ArrowLeft aria-hidden="true" className="size-4" /> {connecting ? "Back to cluster setup" : "Back to home"}
          </Link>
        </nav>
      </header>
      <main aria-label={title} className="relative isolate overflow-hidden">
        <AnimatedGridPattern
          width={48}
          height={48}
          numSquares={18}
          maxOpacity={0.18}
          duration={1.2}
          repeatDelay={0.6}
          weight={accountGridWeight}
          className="-z-10 fill-stone-200/40 stroke-stone-200/70 text-signal [mask-image:radial-gradient(ellipse_at_24%_20%,black,transparent_72%)]"
        />
        <div aria-hidden="true" className="pointer-events-none absolute inset-0 -z-10 bg-[radial-gradient(ellipse_at_20%_5%,rgba(234,88,12,0.09),transparent_52%)]" />
        <div className="mx-auto grid min-h-[calc(100dvh-4.25rem)] max-w-6xl items-center gap-10 px-4 py-10 sm:px-6 sm:py-16 lg:grid-cols-[1.08fr_0.92fr] lg:gap-16">
          <section aria-label="About the Argus workspace" className="hidden min-w-0 lg:block">
            <p className="max-w-xl text-5xl leading-[1.03] font-semibold tracking-[-0.04em] text-balance xl:text-[3.75rem]">
              Stay ahead of <em className="font-serif font-normal tracking-normal text-signal-ink">cluster failures.</em>
            </p>
            <p className="mt-5 max-w-md text-lg leading-relaxed text-muted-foreground">
              Connect your Kubernetes clusters and track incidents and verified fixes in one workspace.
            </p>
            {showCluster && <ClusterHero className="mt-8 max-w-[31rem]" showCaption={false} />}
          </section>
          <motion.section
            aria-label="Account access"
            layout={reducedMotion ? false : "position"}
            transition={{ layout: { duration: 0.2, ease: "easeOut" } }}
            className="account-panel mx-auto w-full min-w-0 max-w-[29rem]"
          >
            {!isLoaded ? (
              <div className={accountCardStyle}>
                <p role="status" className="text-center text-muted-foreground">Loading sign-in…</p>
              </div>
            ) : (
              <AnimatePresence initial={false} mode="wait">
                <motion.div
                  key={signUp ? "sign-up" : "sign-in"}
                  className={accountCardStyle}
                  initial={reducedMotion ? false : { clipPath: accountCardClosed }}
                  animate={{ clipPath: accountCardOpen }}
                  exit={reducedMotion ? undefined : { clipPath: accountCardClosed, transition: { duration: 0.24, ease: "easeInOut" } }}
                  transition={{ duration: reducedMotion ? 0 : 0.3, ease: "easeInOut" }}
                >
                  {form}
                </motion.div>
              </AnimatePresence>
            )}
          </motion.section>
        </div>
      </main>
    </div>
  );
}

function AccountForm({ signUp = false }: { signUp?: boolean }) {
  const [params] = useSearchParams();
  const connecting = params.get("continue") === "connect";
  const redirect = connecting ? CONNECT_PATH : "/dashboard";
  return signUp ? (
    <SignUp
      routing="hash"
      signInUrl={connecting ? CONNECT_SIGN_IN_PATH : "/sign-in"}
      forceRedirectUrl={redirect}
      signInForceRedirectUrl={redirect}
      appearance={accountAppearance}
    />
  ) : (
    <SignIn
      routing="hash"
      signUpUrl={connecting ? "/sign-up?continue=connect" : "/sign-up"}
      forceRedirectUrl={redirect}
      signUpForceRedirectUrl={redirect}
      appearance={accountAppearance}
    />
  );
}

function VerifiedWorkspace({ userId }: { userId: string }) {
  const { getToken } = useAuth();
  const [state, setState] = useState<"checking" | "verified" | "rejected" | "unavailable">("checking");
  useEffect(() => {
    const controller = new AbortController();
    async function verify() {
      const token = await getToken();
      if (!token) return "rejected";
      const response = await fetch("/api/v1/workspace", {
        method: "PUT",
        headers: { Authorization: `Bearer ${token}` },
        cache: "no-store",
        signal: controller.signal,
      });
      if (response.status === 401) return "rejected";
      if (!response.ok) return "unavailable";
      const session: { userId?: string; workspace?: { id?: string } } = await response.json();
      if (session.userId !== userId) return "rejected";
      return session.workspace?.id ? "verified" : "unavailable";
    }
    void verify().then(
      (result) => { if (!controller.signal.aborted) setState(result); },
      () => { if (!controller.signal.aborted) setState("unavailable"); },
    );
    return () => controller.abort();
  }, [getToken, userId]);

  return (
    <HostedFrame account>
      <main className="mx-auto grid max-w-6xl gap-4 px-4 py-10 sm:px-6 sm:py-16">
        <h1 className="text-3xl font-semibold tracking-tight sm:text-4xl">Your Argus workspace</h1>
        {state === "checking" && <p role="status">Opening your workspace…</p>}
        {state === "rejected" && <p role="alert">Sign out and sign in again to open your workspace.</p>}
        {state === "unavailable" && <p role="alert">Could not load your workspace. Refresh to try again.</p>}
        {state === "verified" && <HostedClusters />}
      </main>
    </HostedFrame>
  );
}

function HostedWorkspace() {
  const { isLoaded, isSignedIn, userId, sessionId } = useAuth();
  usePageTitle("Your workspace");
  if (!isLoaded) return <HostedFrame><p role="status" className="p-6">Loading your account…</p></HostedFrame>;
  if (!isSignedIn || !userId) return <Navigate to="/sign-in" replace />;
  return <VerifiedWorkspace userId={userId} key={sessionId} />;
}

export default function HostedAuth() {
  return (
    <Routes>
      <Route element={<AccountLayout />}>
        <Route path="/sign-in" element={<AccountForm />} />
        <Route path="/sign-up" element={<AccountForm signUp />} />
      </Route>
      <Route path="/setup" element={<Navigate to={CONNECT_PATH} replace />} />
      <Route path="/dashboard" element={<HostedWorkspace />} />
      <Route path="*" element={<Navigate to="/dashboard" replace />} />
    </Routes>
  );
}
