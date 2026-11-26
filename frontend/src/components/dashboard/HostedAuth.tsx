import { SignIn, SignUp, UserButton, useAuth } from "@clerk/react";
import { type ReactNode, useEffect, useState } from "react";
import { Link, Navigate, Route, Routes } from "react-router-dom";

import { OwlMark } from "@/components/OwlMark";
import { usePageTitle } from "@/lib/usePageTitle";
import HostedClusters from "./HostedClusters";

const appearance = { elements: { rootBox: "w-full min-w-0", cardBox: "w-full max-w-full" } };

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

function AccountForm({ signUp = false }: { signUp?: boolean }) {
  const { isLoaded, isSignedIn } = useAuth();
  const title = signUp ? "Create your Argus account" : "Sign in to Argus";
  usePageTitle(title);
  if (isSignedIn) return <Navigate to="/dashboard" replace />;
  return (
    <HostedFrame>
      <main className="mx-auto grid w-full max-w-md gap-5 px-4 py-10 sm:py-16">
        <h1 className="text-center text-2xl font-semibold">{title}</h1>
        {!isLoaded ? <p role="status" className="text-center text-muted-foreground">Loading sign-in…</p> : signUp ? (
          <SignUp routing="hash" signInUrl="/sign-in" forceRedirectUrl="/dashboard" appearance={appearance} />
        ) : (
          <SignIn routing="hash" signUpUrl="/sign-up" forceRedirectUrl="/dashboard" appearance={appearance} />
        )}
      </main>
    </HostedFrame>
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
      <Route path="/sign-in" element={<AccountForm />} />
      <Route path="/sign-up" element={<AccountForm signUp />} />
      <Route path="/dashboard" element={<HostedWorkspace />} />
      <Route path="*" element={<Navigate to="/dashboard" replace />} />
    </Routes>
  );
}
