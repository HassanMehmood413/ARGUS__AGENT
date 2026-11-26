import { ClerkProvider, OrganizationSwitcher, SignIn, SignOutButton, useAuth } from "@clerk/react";
import { createContext, type ReactNode, useContext, useEffect, useState } from "react";
import { useLocation } from "react-router-dom";

import { type DashboardAuthConfig, getDashboardAuthConfig } from "@/api/client";
import { OwlMark } from "@/components/OwlMark";

const ClerkAccount = createContext<{ canApprove: boolean } | null>(null);

export function useDashboardAccount() {
  return useContext(ClerkAccount);
}

function AuthScreen({ children }: { children: ReactNode }) {
  return (
    <main data-theme="night" className="grid min-h-dvh place-items-center bg-background p-4">
      <section className="grid w-full min-w-0 max-w-md justify-items-center gap-4 text-center">
        <OwlMark className="size-10" eyes="var(--color-signal)" />
        {children}
      </section>
    </main>
  );
}

function ClerkGate({ organizationId, children }: { organizationId: string; children: ReactNode }) {
  const { isLoaded, isSignedIn, orgId, orgRole } = useAuth();
  const { pathname, search } = useLocation();
  const returnTo = pathname + search;
  if (!isLoaded) {
    return <AuthScreen><p role="status">Loading sign-in…</p></AuthScreen>;
  }
  if (!isSignedIn) {
    return (
      <AuthScreen>
        <h1 className="text-xl font-semibold text-foreground">Sign in to your Argus dashboard</h1>
        <SignIn
          routing="hash"
          forceRedirectUrl={returnTo}
          appearance={{ elements: { rootBox: "w-full min-w-0", cardBox: "w-full max-w-full" } }}
        />
      </AuthScreen>
    );
  }
  if (orgId !== organizationId) {
    return (
      <AuthScreen>
        <h1 className="text-xl font-semibold text-foreground">Select your organization</h1>
        <p className="text-sm text-muted-foreground">
          Choose the organization that owns this Argus installation. If it’s missing, ask your
          administrator for an invitation.
        </p>
        <OrganizationSwitcher hidePersonal />
        <SignOutButton><button type="button" className="min-h-11 underline">Sign out</button></SignOutButton>
      </AuthScreen>
    );
  }
  return (
    <ClerkAccount.Provider value={{ canApprove: orgRole === "org:admin" }}>
      {children}
    </ClerkAccount.Provider>
  );
}

/** The public site never mounts this gate. The dashboard uses its own installed Clerk configuration. */
export function DashboardAuth({ children }: { children: ReactNode }) {
  const [config, setConfig] = useState<DashboardAuthConfig | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    void getDashboardAuthConfig(controller.signal).then((next) => {
      if (!controller.signal.aborted) setConfig(next);
    }).catch(() => {
      if (!controller.signal.aborted) setFailed(true);
    });
    return () => controller.abort();
  }, []);
  if (failed) {
    return <AuthScreen><p role="alert">Could not reach this Argus installation. Check its address and try again.</p></AuthScreen>;
  }
  if (!config) {
    return <AuthScreen><p role="status">Connecting to Argus…</p></AuthScreen>;
  }
  if (!config.required) return children;
  return (
    <ClerkProvider publishableKey={config.publishableKey}>
      <ClerkGate organizationId={config.organizationId}>{children}</ClerkGate>
    </ClerkProvider>
  );
}
