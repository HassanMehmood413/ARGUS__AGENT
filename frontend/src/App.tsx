import { Link, Route, Routes } from "react-router-dom";

import { AccessCodeField } from "./components/AccessCodeField";
import { ApprovalModal } from "./components/ApprovalModal";
import { GraveyardDashboard } from "./components/GraveyardDashboard";
import { IncidentDetail } from "./components/IncidentDetail";
import { useIncidents } from "./state/IncidentsProvider";

/** Page frame: header with the run mode, the current page, and the approval dialog. */
export function App() {
  const { incidents, approvalId, closeApproval, refresh, connected, health } = useIncidents();
  const approvalIncident =
    incidents.find((item) => item.id === approvalId && item.status === "awaiting_approval") ??
    null;

  return (
    <div className="mx-auto flex min-h-screen max-w-6xl flex-col gap-6 p-4">
      <header className="flex flex-col gap-2 border-b border-tomb-stone pb-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Link to="/" className="text-2xl font-bold" title="About Argus Agent">
            Argus Agent <span aria-hidden="true">🤖</span>
          </Link>
          <p role="status" className="text-sm text-fog">
            Live updates: {connected ? "connected" : "connecting…"}
          </p>
        </div>
        <p className="text-sm text-fog">AI on-call agent for Kubernetes.</p>
        {health && (
          <p className="rounded border border-tomb-stone p-2 text-sm">
            {health.dryRun
              ? "Dry-run mode: Argus says what it would do and changes nothing in the cluster."
              : "Live mode: approved fixes are applied to the cluster."}{" "}
            {health.kubernetesMode === "real"
              ? "Data: read from the cluster."
              : "Data: built-in demo apps (no cluster is read)."}{" "}
            {health.llmModel
              ? `Diagnosis: ${health.llmModel}.`
              : "Diagnosis: built-in rules (no LLM is called)."}{" "}
            Watching: {health.watchedNamespaces.join(", ") || "no namespaces"}.
          </p>
        )}
        {health?.accessCodeRequired && <AccessCodeField />}
      </header>

      <main className="flex-1">
        <Routes>
          <Route path="/dashboard" element={<GraveyardDashboard />} />
          <Route path="/incidents/:id" element={<IncidentDetail />} />
          <Route
            path="*"
            element={
              <p>
                Page not found.{" "}
                <Link to="/dashboard" className="underline">
                  Back to all incidents
                </Link>
              </p>
            }
          />
        </Routes>
      </main>

      {approvalIncident && (
        <ApprovalModal
          incident={approvalIncident}
          onClose={closeApproval}
          onDecided={() => {
            closeApproval();
            void refresh();
          }}
        />
      )}
    </div>
  );
}
