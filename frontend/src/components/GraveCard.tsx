import { Link } from "react-router-dom";

import {
  actionLabel,
  podStatus,
  SEVERITY_FOG,
  SEVERITY_LABEL,
  targetName,
} from "../lib/format";
import type { Incident } from "../types/incident";
import { ArgusEyes } from "./ArgusEyes";
import { RiskBadge, StatusBadge } from "./Badges";

interface GraveCardProps {
  incident: Incident;
  /** True while Argus is working on this incident. */
  investigating: boolean;
  /** Open the approval dialog for this incident. */
  onReview: (incidentId: string) => void;
}

/**
 * One incident as a grave: the app's name is the inscription, the pod state is
 * an icon with its Kubernetes name, and the fog over the card thickens with
 * severity. Plain styling in this phase (spec R8.4).
 */
export function GraveCard({ incident, investigating, onReview }: GraveCardProps) {
  const pod = podStatus(incident);
  const headingId = `grave-${incident.id}`;

  return (
    <article
      aria-labelledby={headingId}
      className="relative overflow-hidden rounded-lg border border-tomb-stone bg-night-sky p-4"
    >
      {/* Severity fog: decoration only; the severity is also written below. */}
      <div
        aria-hidden="true"
        data-testid="severity-fog"
        className={`pointer-events-none absolute inset-0 bg-fog ${SEVERITY_FOG[incident.severity]}`}
      />

      <div className="relative flex flex-col gap-3">
        <header className="flex items-start justify-between gap-2">
          <div>
            <h3 id={headingId} className="text-lg font-bold">
              {targetName(incident)}
            </h3>
            <p className="text-sm text-fog">Namespace: {incident.namespace}</p>
          </div>
          {investigating && <ArgusEyes />}
        </header>

        <p className="text-base">
          <span aria-hidden="true">{pod.icon}</span> <span>{pod.label}</span>
        </p>

        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge status={incident.status} />
          <span className="text-sm text-fog">Severity: {SEVERITY_LABEL[incident.severity]}</span>
        </div>

        {incident.proposedAction && (
          <p className="flex flex-wrap items-center gap-2 text-sm">
            <span>Proposed fix: {actionLabel(incident.proposedAction)}</span>
            {incident.risk && <RiskBadge risk={incident.risk} />}
          </p>
        )}

        <div className="flex flex-wrap gap-2">
          <Link
            to={`/incidents/${incident.id}`}
            className="rounded border border-tomb-stone px-3 py-1.5 text-sm underline"
          >
            Open case file
            <span className="sr-only"> for {targetName(incident)}</span>
          </Link>
          {incident.status === "awaiting_approval" && (
            <button
              type="button"
              onClick={() => onReview(incident.id)}
              className="rounded border border-ghost-white bg-ghost-white px-3 py-1.5 text-sm font-semibold text-night-sky"
            >
              Review fix
              <span className="sr-only"> for {targetName(incident)}</span>
            </button>
          )}
        </div>
      </div>
    </article>
  );
}
