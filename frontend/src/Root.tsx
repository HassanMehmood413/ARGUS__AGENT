import { ClerkProvider } from "@clerk/react";
import { lazy, Suspense } from "react";
import { Navigate, Route, Routes, useNavigate } from "react-router-dom";

import { App } from "./App";
import { DashboardAuth } from "./components/dashboard/DashboardAuth";
import { CONNECT_PATH, hostedClerkKey, isPublicSite } from "./lib/site";
import { IncidentsProvider } from "./state/IncidentsProvider";

// Its own chunk: the dashboard does not load the landing page (spec R4.5).
const LandingPage = lazy(() => import("./pages/LandingPage"));
const HostedAuth = lazy(() => import("./components/dashboard/HostedAuth"));

/**
 * The landing page and its Connect form need no backend; the dashboard has
 * its live connection (spec phase-5-landing R1).
 */
export function Root() {
  const clerkKey = hostedClerkKey();
  const navigate = useNavigate();
  const routes = (
    <Routes>
      <Route
        path="/"
        element={
          <Suspense fallback={<div className="min-h-dvh bg-background" />}>
            <LandingPage />
          </Suspense>
        }
      />
      <Route path="/connect" element={<Navigate to={CONNECT_PATH} replace />} />
      <Route
        path="*"
        element={
          clerkKey ? (
            <Suspense fallback={<p role="status" className="p-6">Loading sign-in…</p>}>
              <HostedAuth />
            </Suspense>
          ) : isPublicSite() ? (
            <Navigate to={CONNECT_PATH} replace />
          ) : (
            <DashboardAuth>
              <IncidentsProvider>
                <App />
              </IncidentsProvider>
            </DashboardAuth>
          )
        }
      />
    </Routes>
  );

  return clerkKey ? (
    <ClerkProvider
      publishableKey={clerkKey}
      signInUrl="/sign-in"
      signUpUrl="/sign-up"
      afterSignOutUrl="/"
      routerPush={(to) => navigate(to)}
      routerReplace={(to) => navigate(to, { replace: true })}
    >
      {routes}
    </ClerkProvider>
  ) : routes;
}
