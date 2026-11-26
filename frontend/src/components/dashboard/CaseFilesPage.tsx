import { useState } from "react";

import { listIncidents } from "../../api/client";
import { isOpen } from "../../lib/format";
import { usePageTitle } from "../../lib/usePageTitle";
import { cn } from "../../lib/utils";
import { useLiveResource } from "../../state/useLiveResource";
import type { Incident } from "../../types/incident";
import { CaseFileList } from "./CaseFileList";
import { BUTTON_QUIET } from "./ui";

/** The case files page lists more than the graveyard (spec phase-5-haunted-ui). */
export const CASE_FILES_LIMIT = 200;

function loadCaseFiles() {
  return listIncidents(CASE_FILES_LIMIT);
}

const FILTERS = [
  { label: "All incidents", matches: () => true },
  {
    label: "Active issues",
    matches: (incident: Incident) =>
      isOpen(incident.status) || incident.status === "escalated" || incident.status === "failed",
  },
  {
    label: "Waiting for approval",
    matches: (incident: Incident) => incident.status === "awaiting_approval",
  },
  {
    label: "Verified fixes",
    matches: (incident: Incident) =>
      incident.status === "resolved" && incident.verification?.outcome === "healthy",
  },
] as const satisfies readonly { label: string; matches: (incident: Incident) => boolean }[];

/** Every investigation Argus has made, newest first (spec R1.8). */
export function CaseFilesPage() {
  usePageTitle("Issues and fixes");
  const { data, error, loading } = useLiveResource(loadCaseFiles);
  const incidents = data ?? [];
  const [filter, setFilter] = useState<(typeof FILTERS)[number]>(FILTERS[0]);
  const visible = incidents.filter(filter.matches);

  return (
    <div className="flex flex-col gap-6">
      <header className="flex flex-col gap-2">
        <h1 className="font-serif text-4xl tracking-tight italic sm:text-5xl">Issues and fixes</h1>
        <p className="text-muted-foreground">
          See what needs attention and which fixes Argus verified. Open any incident to see the
          affected application, what Argus found and what happened next.
        </p>
        {incidents.length > 0 && (
          <div role="group" aria-label="Filter incidents" className="mt-2 flex flex-wrap gap-2">
            {FILTERS.map((option) => (
              <button
                key={option.label}
                type="button"
                aria-pressed={filter === option}
                className={cn(BUTTON_QUIET, "aria-pressed:border-signal aria-pressed:text-signal-ink")}
                onClick={() => setFilter(option)}
              >
                {option.label}
              </button>
            ))}
          </div>
        )}
      </header>

      {error && (
        <p role="alert" className="rounded-2xl border border-foreground/20 bg-card p-4 text-sm">
          Incidents could not be loaded: {error}.
        </p>
      )}

      {loading && data === null ? (
        <p role="status" className="text-muted-foreground">
          Loading incidents…
        </p>
      ) : incidents.length === 0 ? (
        !error && (
          <p className="text-muted-foreground">
            No incidents yet. Argus will list detected issues and fixes here.
          </p>
        )
      ) : (
        <section aria-label="Incidents" className="rounded-2xl border border-border bg-card p-2">
          {visible.length > 0 ? (
            <CaseFileList incidents={visible} />
          ) : (
            <p role="status" className="px-3 py-4 text-sm text-muted-foreground">
              No incidents match this filter.
            </p>
          )}
          {incidents.length === CASE_FILES_LIMIT && (
            <p className="px-3 py-3 text-sm text-faint">
              The newest {CASE_FILES_LIMIT} are shown.
            </p>
          )}
        </section>
      )}
    </div>
  );
}
