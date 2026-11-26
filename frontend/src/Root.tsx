import { lazy, Suspense } from "react";
import { Navigate, Route, Routes } from "react-router-dom";

import { App } from "./App";
import { CONNECT_PATH, isPublicSite } from "./lib/site";
import { IncidentsProvider } from "./state/IncidentsProvider";

// Its own chunk: the dashboard does not load the landing page (spec R4.5).
const LandingPage = lazy(() => import("./pages/LandingPage"));

/**
 * The landing page and its Connect form need no backend; the dashboard has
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
      <Route path="/connect" element={<Navigate to={CONNECT_PATH} replace />} />
      <Route
        path="*"
        element={
          isPublicSite() ? (
            <Navigate to={CONNECT_PATH} replace />
          ) : (
            <IncidentsProvider>
              <App />
            </IncidentsProvider>
          )
        }
      />
    </Routes>
  );
}
