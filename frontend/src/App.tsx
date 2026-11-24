import { lazy, Suspense, useEffect, useState } from "react";
import { Link, Route, Routes } from "react-router-dom";

import { getIncident } from "./api/client";
import { AppShell } from "./components/dashboard/AppShell";
import { Graveyard } from "./components/dashboard/Graveyard";
import { RitualDialog } from "./components/dashboard/RitualDialog";

// The graveyard is the page people open; the others load the first time they are
// visited, so the first page has less to parse (a 55 ms long task while loading,
// measured with the whole dashboard in one bundle).
const CaseFilesPage = lazy(() =>
  import("./components/dashboard/CaseFilesPage").then((module) => ({ default: module.CaseFilesPage })),
);
const CaseFile = lazy(() =>
  import("./components/dashboard/CaseFile").then((module) => ({ default: module.CaseFile })),
);
const SummoningCircle = lazy(() =>
  import("./components/dashboard/SummoningCircle").then((module) => ({
    default: module.SummoningCircle,
  })),
);
import { usePageTitle } from "./lib/usePageTitle";
import { useIncidents } from "./state/IncidentsProvider";
import type { Incident } from "./types/incident";

function NotFound() {
  usePageTitle("Not found");
  return (
    <div className="flex flex-col gap-3">
      <h1 className="font-serif text-4xl italic">Nothing buried here</h1>
      <p className="text-muted-foreground">
        This page does not exist.{" "}
        <Link to="/dashboard" className="font-medium text-signal-ink underline">
          Back to the graveyard
        </Link>
      </p>
    </div>
  );
}

/**
 * The incident whose approval dialog is open: from the bounded list when it is
 * there, otherwise read on its own, so an older incident can still be decided.
 */
function useApprovalIncident(approvalId: string | null, incidents: Incident[]): Incident | null {
  const listed = incidents.find((item) => item.id === approvalId) ?? null;
  const [fetched, setFetched] = useState<Incident | null>(null);

  useEffect(() => {
    if (approvalId === null || listed !== null) {
      return;
    }
    let cancelled = false;
    getIncident(approvalId).then(
      (incident) => {
        if (!cancelled) {
          setFetched(incident);
        }
      },
      () => {
        // The dialog simply does not open; the grave still offers the review.
      },
    );
    return () => {
      cancelled = true;
    };
  }, [approvalId, listed]);

  const candidate = listed ?? (fetched?.id === approvalId ? fetched : null);
  return candidate?.status === "awaiting_approval" ? candidate : null;
}

/** The dashboard: its frame, the current page, and the approval dialog. */
export function App() {
  const { incidents, approvalId, closeApproval, refresh, health } = useIncidents();
  const approvalIncident = useApprovalIncident(approvalId, incidents);

  return (
    <AppShell>
      {/* While a page's code loads, the shell and its navigation stay; the page's
          place is held so nothing jumps when it arrives. */}
      <Suspense fallback={<div aria-busy="true" className="min-h-[60vh]" />}>
        <Routes>
          <Route path="/dashboard" element={<Graveyard />} />
          <Route path="/incidents" element={<CaseFilesPage />} />
          <Route path="/incidents/:id" element={<CaseFile />} />
          <Route path="/setup" element={<SummoningCircle />} />
          <Route path="*" element={<NotFound />} />
        </Routes>
      </Suspense>

      {approvalIncident && (
        <RitualDialog
          // A dialog belongs to one incident: its name and reason never carry over.
          key={approvalIncident.id}
          incident={approvalIncident}
          threshold={health?.confidenceThreshold ?? 0.8}
          onClose={closeApproval}
          onDecided={() => {
            closeApproval();
            void refresh();
          }}
        />
      )}
    </AppShell>
  );
}
