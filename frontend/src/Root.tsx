import { lazy, Suspense } from "react";
import { Route, Routes } from "react-router-dom";

import { App } from "./App";
import { IncidentsProvider } from "./state/IncidentsProvider";

// Its own chunk: the dashboard does not load the landing page (spec R4.5).
const LandingPage = lazy(() => import("./pages/LandingPage"));

/**
 * The landing page at / needs no backend; everything else is the dashboard, with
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
