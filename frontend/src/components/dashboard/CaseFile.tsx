import {
  ArrowLeft,
  FileSearch,
  Hand,
  ListChecks,
  ScanEye,
  ScrollText,
  Search,
  Stamp,
  Wrench,
} from "lucide-react";
import { useEffect, useId, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { ApiError, getIncident, getIncidentEvents } from "../../api/client";
import {
  ACTION_STATUS_LABEL,
  actionLabel,
  diagnosisSource,
  formatDuration,
  formatTime,
  isOpen,
  SEVERITY_LABEL,
  targetName,
  withoutDashes,
} from "../../lib/format";
import { usePageTitle } from "../../lib/usePageTitle";
import { useIncidents } from "../../state/IncidentsProvider";
import type { ActionRecord, Incident, IncidentEvent, IncidentStatus } from "../../types/incident";
import { RiskBadge, StatusBadge } from "../Badges";
import { ConfidenceMeter } from "./ConfidenceMeter";
import { EvidencePanel } from "./EvidencePanel";
import { OwlEyes } from "./OwlEyes";
import { Panel } from "./Panel";
import { ReportView } from "./ReportView";
import { Timeline } from "./Timeline";
import { escalationNote } from "./timelineText";
import { BUTTON_PRIMARY } from "./ui";

const ICON = "size-4 text-muted-foreground";

const AT_WORK: ReadonlySet<IncidentStatus> = new Set([
  "pending",
  "investigating",
  "fixing",
  "verifying",
]);

function ActionResult({ record }: { record: ActionRecord }) {
  const label = actionLabel(record.name);
  return (
    <li className="flex flex-col gap-2">
      <p>
        <span className="font-semibold">{label}</span>: {ACTION_STATUS_LABEL[record.status]}
      </p>
      <p className="text-sm text-muted-foreground">{record.message}</p>
      {record.changes.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm" aria-label={`Changes made by ${label}`}>
            <thead className="text-xs text-faint">
              <tr>
                <th scope="col" className="py-1.5 pr-4 font-medium">
                  Field
                </th>
                <th scope="col" className="py-1.5 pr-4 font-medium">
                  Before
                </th>
                <th scope="col" className="py-1.5 font-medium">
                  After
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border border-t border-border">
              {record.changes.map((change) => (
                <tr key={change.field}>
                  <td className="py-1.5 pr-4">{change.field}</td>
                  <td className="py-1.5 pr-4 font-mono text-muted-foreground">
                    {change.before ?? "none"}
                  </td>
                  <td className="py-1.5 font-mono">{change.after ?? "none"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {record.status === "dry_run" && (
        <p className="text-sm text-muted-foreground">
          Dry run: nothing was changed in the cluster.
        </p>
      )}
    </li>
  );
}

/** What is asked of a person, or what a person decided. */
function Decision({
  incident,
  onReview,
}: {
  incident: Incident;
  onReview: (incidentId: string) => void;
}) {
  const headingId = useId();
  if (incident.status === "awaiting_approval") {
    return (
      <section
        aria-labelledby={headingId}
        className="rounded-2xl border border-signal bg-signal-soft p-5"
      >
        <h2
          id={headingId}
          className="flex items-center gap-2 text-sm font-semibold text-signal-ink"
        >
          <Stamp aria-hidden="true" className="size-4" />
          Waiting for your approval
        </h2>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <span className="text-lg">
            Argus wants to{" "}
            {incident.proposedAction
              ? actionLabel(incident.proposedAction).toLowerCase()
              : "apply a fix"}
            .
          </span>
          {incident.risk && <RiskBadge risk={incident.risk} />}
        </div>
        {incident.heldBack && <p className="mt-2 text-sm">{incident.heldBack.note}</p>}
        <button
          type="button"
          onClick={() => onReview(incident.id)}
          className={`${BUTTON_PRIMARY} mt-4`}
        >
          Review fix
        </button>
      </section>
    );
  }
  if (incident.decision && incident.decidedBy) {
    return (
      <p className="rounded-2xl border border-border bg-card p-4 text-sm">
        {incident.decision === "approved" ? "Approved" : "Rejected"} by{" "}
        <strong className="font-semibold">{incident.decidedBy}</strong>
        {incident.decidedAt && <> on {formatTime(incident.decidedAt)}</>}
        {incident.decisionReason && <>: {incident.decisionReason}</>}
      </p>
    );
  }
  if (incident.heldBack) {
    return <p className="text-sm text-muted-foreground">{incident.heldBack.note}</p>;
  }
  return null;
}

function Found({ incident, threshold }: { incident: Incident; threshold: number }) {
  const diagnosis = incident.diagnosis;
  if (!diagnosis) {
    return <p className="text-muted-foreground">Argus has not diagnosed this incident yet.</p>;
  }
  return (
    <div className="flex flex-col gap-6">
      <div>
        <p className="text-lg leading-snug">{withoutDashes(diagnosis.rootCause)}</p>
        {diagnosis.reasoning && (
          <p className="mt-2 text-sm leading-relaxed text-muted-foreground">
            {withoutDashes(diagnosis.reasoning)}
          </p>
        )}
      </div>
      <div className="grid grid-cols-1 gap-5 sm:grid-cols-2">
        <ConfidenceMeter
          confidence={incident.confidence ?? diagnosis.confidence}
          threshold={threshold}
        />
        <div className="text-sm">
          <p className="text-muted-foreground">Diagnosed by</p>
          <p className="mt-1">{diagnosisSource(diagnosis)}</p>
        </div>
      </div>
      {diagnosis.evidenceRefs.length > 0 && (
        <div>
          <h3 className="text-sm font-semibold">Based on</h3>
          <ul className="mt-1.5 list-disc pl-5 text-sm text-muted-foreground">
            {diagnosis.evidenceRefs.map((ref) => (
              <li key={ref}>{ref}</li>
            ))}
          </ul>
        </div>
      )}
      <div>
        <h3 className="text-sm font-semibold">Proposed fix</h3>
        {diagnosis.proposedActions.length === 0 ? (
          <p className="mt-1.5 text-sm text-muted-foreground">No fix was proposed.</p>
        ) : (
          <ul className="mt-1.5 flex flex-col gap-2 text-sm">
            {diagnosis.proposedActions.map((fix) => (
              <li key={fix.type}>
                <span className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{actionLabel(fix.type)}</span>
                  {incident.risk && <RiskBadge risk={incident.risk} />}
                </span>
                <span className="mt-1 block text-muted-foreground">{withoutDashes(fix.reason)}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
      {diagnosis.guardrailNotes.length > 0 && (
        <div>
          <h3 className="text-sm font-semibold">What the guardrails changed</h3>
          <ul
            className="mt-1.5 list-disc pl-5 text-sm text-muted-foreground"
            aria-label="Guardrail notes"
          >
            {diagnosis.guardrailNotes.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

/**
 * One incident's whole story (spec phase-5-haunted-ui R2): what is asked of
 * you, why Argus did not act, what it found and how sure it is, the fix as it
 * ran and the check after it, the timeline, the evidence and the report.
 */
export function CaseFile() {
  const { id = "" } = useParams<{ id: string }>();
  const { incidents, lastEvent, openApproval, health } = useIncidents();

  const fromList = incidents.find((item) => item.id === id) ?? null;
  const [fetched, setFetched] = useState<Incident | null>(null);
  const [events, setEvents] = useState<IncidentEvent[]>([]);
  const [notFound, setNotFound] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const incident = fromList ?? (fetched?.id === id ? fetched : null);
  usePageTitle(incident ? `${targetName(incident)}: case file` : "Case file");

  // Read again whenever an event about this incident arrives.
  const eventTick = lastEvent?.incident_id === id ? lastEvent : null;

  useEffect(() => {
    let cancelled = false;
    setNotFound(false);
    setError(null);

    void (async () => {
      try {
        const [one, timeline] = await Promise.all([getIncident(id), getIncidentEvents(id)]);
        if (!cancelled) {
          setFetched(one);
          setEvents(timeline);
        }
      } catch (cause) {
        if (cancelled) {
          return;
        }
        if (cause instanceof ApiError && cause.status === 404) {
          setNotFound(true);
        } else {
          setError(cause instanceof Error ? cause.message : "Could not load the incident");
        }
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [id, eventTick]);

  const back = (
    <Link
      to="/dashboard"
      className="inline-flex min-h-11 w-fit items-center gap-2 text-sm text-muted-foreground transition-colors duration-150 hover:text-foreground"
    >
      <ArrowLeft aria-hidden="true" className="size-4" />
      Back to the graveyard
    </Link>
  );

  if (notFound) {
    return (
      <div className="flex flex-col gap-3">
        {back}
        <p role="alert" className="text-lg">
          This incident does not exist.
        </p>
      </div>
    );
  }

  if (!incident) {
    return (
      <div className="flex flex-col gap-3">
        {back}
        {error ? (
          <p role="alert">{error}</p>
        ) : (
          <p role="status" className="text-muted-foreground">
            Opening the case file…
          </p>
        )}
      </div>
    );
  }

  const threshold = health?.confidenceThreshold ?? 0.8;

  return (
    <div className="flex flex-col gap-6">
      <header className="flex flex-col gap-3">
        {back}
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <h1 className="font-serif text-4xl tracking-tight break-all italic sm:text-5xl">
            {targetName(incident)}
          </h1>
          <StatusBadge status={incident.status} />
          {AT_WORK.has(incident.status) && <OwlEyes />}
        </div>
        <ul className="flex flex-wrap gap-x-5 gap-y-1 text-sm text-muted-foreground">
          <li>
            Namespace <span className="font-mono text-foreground">{incident.namespace}</span>
          </li>
          <li>Severity: {SEVERITY_LABEL[incident.severity]}</li>
          <li>{incident.source === "manual" ? "Started by hand" : "From an alert"}</li>
          <li>Opened {formatTime(incident.createdAt)}</li>
          {!isOpen(incident.status) && (
            <li>Handled in {formatDuration(incident.createdAt, incident.updatedAt)}</li>
          )}
        </ul>
        {error && (
          <p role="alert" className="text-sm">
            {error}
          </p>
        )}
      </header>

      <Decision incident={incident} onReview={openApproval} />

      {incident.status === "escalated" && (
        <Panel
          title="Why Argus did not act"
          icon={<Hand aria-hidden="true" className="size-4 text-signal" />}
          className="border-foreground/20"
        >
          <p className="text-lg leading-snug">
            {withoutDashes(incident.diagnosis?.escalationReason ?? "") ||
              "No safe automatic fix is known for this problem."}
          </p>
          <p className="mt-2 text-sm text-muted-foreground">
            {escalationNote(incident.actions)} The diagnosis and the evidence below are what a
            person needs to take it from here.
          </p>
        </Panel>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <div className="flex min-w-0 flex-col gap-6">
          <Panel title="What Argus found" icon={<Search aria-hidden="true" className={ICON} />}>
            <Found incident={incident} threshold={threshold} />
          </Panel>

          {incident.actions.length > 0 && (
            <Panel title="What Argus changed" icon={<Wrench aria-hidden="true" className={ICON} />}>
              <ul className="flex flex-col gap-5">
                {incident.actions.map((record) => (
                  <ActionResult key={record.name} record={record} />
                ))}
              </ul>
            </Panel>
          )}

          {incident.verification && (
            <Panel title="Verification" icon={<ScanEye aria-hidden="true" className={ICON} />}>
              <p className="font-medium">
                {incident.verification.outcome === "healthy"
                  ? `The app recovered: healthy and stable ${incident.verification.seconds} s after the fix.`
                  : `The app did not recover within ${incident.verification.seconds} s of the fix.`}
              </p>
              <p className="mt-1 text-sm text-muted-foreground">
                Last look: {incident.verification.detail}
              </p>
            </Panel>
          )}

          <Panel title="Evidence" icon={<FileSearch aria-hidden="true" className={ICON} />}>
            <EvidencePanel incident={incident} />
          </Panel>

          <Panel title="Report" icon={<ScrollText aria-hidden="true" className={ICON} />}>
            {incident.report ? (
              <ReportView markdown={incident.report} />
            ) : (
              <p className="text-sm text-muted-foreground">
                The report is written when the incident is closed.
              </p>
            )}
          </Panel>
        </div>

        <Panel
          title="Timeline"
          icon={<ListChecks aria-hidden="true" className={ICON} />}
          className="lg:sticky lg:top-24 lg:max-h-[calc(100dvh-7rem)] lg:self-start lg:overflow-y-auto"
        >
          <Timeline events={events} />
        </Panel>
      </div>
    </div>
  );
}
