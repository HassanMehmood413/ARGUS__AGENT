import { lazy, Suspense } from "react";
import { Route, Routes } from "react-router-dom";

import { App } from "./App";
import { IncidentsProvider } from "./state/IncidentsProvider";

// Its own chunk: the dashboard does not load the landing page (spec R4.5).
const LandingPage = lazy(() => import("./pages/LandingPage"));
const ConnectPage = lazy(() => import("./pages/ConnectPage"));

/**
 * The landing and Connect pages need no backend; the dashboard has
 * its live connection (spec phase-5-landing R1).
 */
export function Root() {
  return (
    <Routes>
      <Route
        path="/"
        element={
          <Suspense fallback={<div className="min-h-dvh bg-background" />}>
            <LandingPage />
          </Suspense>
        }
      />
      <Route
        path="/connect"
        element={
          <Suspense fallback={<div className="min-h-dvh bg-background" />}>
            <ConnectPage />
          </Suspense>
        }
      />
      <Route
        path="*"
        element={
          <IncidentsProvider>
            <App />
          </IncidentsProvider>
        }
      />
    </Routes>
  );
}
