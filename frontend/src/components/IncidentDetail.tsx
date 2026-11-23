import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { ApiError, getIncident, getIncidentEvents } from "../api/client";
import {
  ACTION_STATUS_LABEL,
  actionLabel,
  diagnosisSource,
  formatConfidence,
  formatDuration,
  formatMemoryUse,
  formatMillicores,
  formatRestartRate,
  formatTime,
  isOpen,
  podStatus,
  SEVERITY_LABEL,
  targetName,
} from "../lib/format";
import { useIncidents } from "../state/IncidentsProvider";
import type { ActionRecord, Incident, IncidentEvent } from "../types/incident";
import { ArgusEyes } from "./ArgusEyes";
import { RiskBadge, StatusBadge } from "./Badges";

/** One line of plain text for an event in the timeline. */
function describeEvent(event: IncidentEvent): string {
  const payload = event.payload;
  switch (event.type) {
    case "node_entered":
      return payload.node === "start"
        ? "Investigation started"
        : `Step finished: ${String(payload.node ?? "unknown")}`;
    case "llm_called":
      return (
        `LLM call ${String(payload.attempt ?? "?")} to ${String(payload.model ?? "the model")}: ` +
        `${payload.outcome === "ok" ? "answered" : `failed (${String(payload.outcome)})`} ` +
        `in ${String(payload.duration_ms ?? "?")} ms`
      );
    case "analysis_complete":
      return `Diagnosis: ${String(payload.root_cause ?? "analysis complete")}`;
    case "fix_proposed":
      return payload.held_back
        ? `A fix was proposed. ${String(payload.held_back)}`
        : "A fix was proposed";
    case "awaiting_approval":
      return "Waiting for a human to approve the fix";
    case "decision_recorded": {
      const verdict = payload.decision === "approved" ? "Approved" : "Rejected";
      const reason = payload.reason ? `: ${String(payload.reason)}` : "";
      return `${verdict} by ${String(payload.approver ?? "an unnamed approver")}${reason}`;
    }
    case "action_finished": {
      const status = payload.status as ActionRecord["status"] | undefined;
      const label = status ? (ACTION_STATUS_LABEL[status] ?? status) : "finished";
      return `${actionLabel(String(payload.name ?? "action"))}: ${label}. ${String(payload.message ?? "")}`.trim();
    }
    case "fix_started":
      return `Applying the fix: ${
        Array.isArray(payload.actions) ? payload.actions.map(String).join(", ") : "the fix"
      }`;
    case "fix_applied":
      return describeFix(payload.results);
    case "verification_started":
      return `Watching the app recover (up to ${String(payload.timeout_seconds ?? "?")} s)`;
    case "verification_finished":
      return payload.outcome === "healthy"
        ? `The app is healthy again (checked for ${String(payload.seconds ?? "?")} s)`
        : `The app did not recover within ${String(payload.seconds ?? "?")} s`;
    case "escalated":
      return `Handed to a human: ${String(payload.reason ?? "no safe fix is known")}`;
    case "notification_sent":
      return `Notified ${channelName(payload.channel)}`;
    case "notification_failed":
      return `Could not notify ${channelName(payload.channel)} (${String(payload.kind ?? "error")})`;
    case "report_written":
      return `Report written (status: ${String(payload.status ?? "unknown")})`;
    case "error":
      return `Error: ${String(payload.message ?? "unknown error")}`;
    default:
      return event.type;
  }
}

function channelName(channel: unknown): string {
  if (channel === "slack") return "Slack";
  if (channel === "telegram") return "Telegram";
  return "the webhook";
}

/** The fix_applied event in words, from the status of each action. */
function describeFix(results: unknown): string {
  const statuses = Array.isArray(results)
    ? results.map((result) => (result as Partial<ActionRecord>).status)
    : [];
  if (statuses.length > 0 && statuses.every((status) => status === "dry_run")) {
    return "Dry run: the fix was recorded, nothing was changed";
  }
  if (statuses.length > 0 && statuses.every((status) => status === "applied")) {
    return "The fix was applied";
  }
  const last = statuses.at(-1);
  return last ? `The fix stopped: ${ACTION_STATUS_LABEL[last]}` : "The fix finished";
}

/** What the escalation section says about the cluster, from what the fix did. */
function escalationNote(actions: ActionRecord[]): string {
  if (actions.some((record) => record.status === "uncertain")) {
    return "A change may or may not have been made: check the Deployment before acting.";
  }
  if (actions.some((record) => record.status === "applied")) {
    return "Argus changed the Deployment: see What Argus changed.";
  }
  return "Nothing was changed.";
}

function ActionResult({ record }: { record: ActionRecord }) {
  const label = actionLabel(record.name);
  return (
    <li className="flex flex-col gap-1">
      <p>
        <span className="font-semibold">{label}</span>: {ACTION_STATUS_LABEL[record.status]}
      </p>
      <p className="text-sm">{record.message}</p>
      {record.changes.length > 0 && (
        <table className="w-fit text-left text-sm" aria-label={`Changes made by ${label}`}>
          <thead>
            <tr>
              <th scope="col" className="pr-4">
                Field
              </th>
              <th scope="col" className="pr-4">
                Before
              </th>
              <th scope="col">After</th>
            </tr>
          </thead>
          <tbody>
            {record.changes.map((change) => (
              <tr key={change.field}>
                <td className="pr-4">{change.field}</td>
                <td className="pr-4">{change.before ?? "none"}</td>
                <td>{change.after ?? "none"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {record.status === "dry_run" && (
        <p className="text-sm text-fog">Dry run: nothing was changed in the cluster.</p>
      )}
    </li>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="rounded-lg border border-tomb-stone p-4">
      <h2 className="mb-2 text-lg font-bold">{title}</h2>
      {children}
    </section>
  );
}

/**
 * The incident "case file" (spec R8.9): status, diagnosis, evidence, timeline
 * and report for one incident. Plain styling in this phase.
 */
export function IncidentDetail() {
  const { id = "" } = useParams<{ id: string }>();
  const { incidents, lastEvent, investigatingId, openApproval } = useIncidents();

  const fromList = incidents.find((item) => item.id === id) ?? null;
  const [fetched, setFetched] = useState<Incident | null>(null);
  const [events, setEvents] = useState<IncidentEvent[]>([]);
  const [notFound, setNotFound] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const incident = fromList ?? fetched;
  // Re-load whenever an event about this incident arrives.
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

  if (notFound) {
    return (
      <div className="flex flex-col gap-3">
        <p role="alert">This incident does not exist.</p>
        <Link to="/dashboard" className="underline">
          Back to all incidents
        </Link>
      </div>
    );
  }

  if (!incident) {
    return error ? <p role="alert">{error}</p> : <p role="status">Loading incident…</p>;
  }

  const pod = podStatus(incident);
  const diagnosis = incident.diagnosis;
  const evidence = incident.evidence;

  return (
    <div className="flex flex-col gap-4">
      <Link to="/dashboard" className="underline">
        ← Back to all incidents
      </Link>

      <header className="flex flex-col gap-2">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-bold">{targetName(incident)}</h1>
          <StatusBadge status={incident.status} />
          {incident.id === investigatingId && <ArgusEyes />}
        </div>
        <p className="text-sm text-fog">
          Namespace: {incident.namespace} · Severity: {SEVERITY_LABEL[incident.severity]} ·
          Source: {incident.source} · Opened: {formatTime(incident.createdAt)}
          {!isOpen(incident.status) && (
            <> · Handled in {formatDuration(incident.createdAt, incident.updatedAt)}</>
          )}
        </p>
        {incident.heldBack && <p className="text-sm">{incident.heldBack.note}</p>}
        {incident.decision && incident.decidedBy && (
          <p className="text-sm">
            {incident.decision === "approved" ? "Approved" : "Rejected"} by{" "}
            <strong>{incident.decidedBy}</strong>
            {incident.decidedAt && <> on {formatTime(incident.decidedAt)}</>}
            {incident.decisionReason && <>: {incident.decisionReason}</>}
          </p>
        )}
        {incident.status === "awaiting_approval" && (
          <div>
            <button
              type="button"
              onClick={() => openApproval(incident.id)}
              className="rounded border border-ghost-white bg-ghost-white px-4 py-2 font-semibold text-night-sky"
            >
              Review fix
            </button>
          </div>
        )}
        {error && <p role="alert">{error}</p>}
      </header>

      {incident.status === "escalated" && (
        <Section title="Why Argus did not act">
          <p>{diagnosis?.escalationReason || "No safe automatic fix is known for this problem."}</p>
          <p className="mt-1 text-sm text-fog">
            {escalationNote(incident.actions)} The diagnosis and the evidence below are what a
            human needs to take it from here.
          </p>
        </Section>
      )}

      <Section title="Diagnosis">
        {diagnosis ? (
          <div className="flex flex-col gap-2">
            <p className="font-semibold">{diagnosis.rootCause}</p>
            {diagnosis.reasoning && <p>{diagnosis.reasoning}</p>}
            <p className="text-sm text-fog">
              Category: {diagnosis.category} · Confidence:{" "}
              {formatConfidence(diagnosis.confidence)} · Diagnosed by{" "}
              {diagnosisSource(diagnosis)}
            </p>
            {diagnosis.evidenceRefs.length > 0 && (
              <div>
                <h3 className="text-sm font-semibold">Based on</h3>
                <ul className="list-disc pl-5 text-sm">
                  {diagnosis.evidenceRefs.map((ref) => (
                    <li key={ref}>{ref}</li>
                  ))}
                </ul>
              </div>
            )}
            <div>
              <h3 className="text-sm font-semibold">Proposed fix</h3>
              {diagnosis.proposedActions.length === 0 ? (
                <p className="text-sm">No fix was proposed.</p>
              ) : (
                <ul className="flex flex-col gap-1 text-sm">
                  {diagnosis.proposedActions.map((fix) => (
                    <li key={fix.type}>
                      <span className="font-semibold">{actionLabel(fix.type)}</span>{" "}
                      {incident.risk && <RiskBadge risk={incident.risk} />}
                      <span className="block">{fix.reason}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
            {diagnosis.guardrailNotes.length > 0 && (
              <div>
                <h3 className="text-sm font-semibold">What the guardrails changed</h3>
                <ul className="list-disc pl-5 text-sm" aria-label="Guardrail notes">
                  {diagnosis.guardrailNotes.map((note) => (
                    <li key={note}>{note}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        ) : (
          <p>Argus has not diagnosed this incident yet.</p>
        )}
      </Section>

      {incident.verification && (
        <Section title="Verification">
          <p className="font-semibold">
            {incident.verification.outcome === "healthy"
              ? `The app recovered: healthy and stable ${incident.verification.seconds} s after the fix.`
              : `The app did not recover within ${incident.verification.seconds} s of the fix.`}
          </p>
          <p className="text-sm">Last look: {incident.verification.detail}</p>
        </Section>
      )}

      {incident.actions.length > 0 && (
        <Section title="What Argus changed">
          <ul className="flex flex-col gap-3">
            {incident.actions.map((record) => (
              <ActionResult key={record.name} record={record} />
            ))}
          </ul>
        </Section>
      )}

      <Section title="Evidence">
        {evidence ? (
          <div className="flex flex-col gap-3">
            <p>
              <span aria-hidden="true">{pod.icon}</span> Pod state: {pod.label}
            </p>
            {evidence.pod && (
              <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
                <dt className="font-semibold">Pod</dt>
                <dd>{evidence.pod.name}</dd>
                <dt className="font-semibold">Container</dt>
                <dd>{evidence.pod.container || "unknown"}</dd>
                <dt className="font-semibold">Image</dt>
                <dd>{evidence.pod.image}</dd>
                <dt className="font-semibold">Restarts</dt>
                <dd>{evidence.pod.restartCount}</dd>
                <dt className="font-semibold">Last termination</dt>
                <dd>
                  {evidence.pod.lastTerminationReason ?? "none"}
                  {typeof evidence.pod.lastExitCode === "number" &&
                    ` (exit code ${evidence.pod.lastExitCode})`}
                </dd>
                <dt className="font-semibold">Node</dt>
                <dd>{evidence.pod.node || "unknown"}</dd>
              </dl>
            )}
            {evidence.deployment && (
              <div>
                <h3 className="text-sm font-semibold">Deployment</h3>
                <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
                  <dt className="font-semibold">Name</dt>
                  <dd>{evidence.deployment.name}</dd>
                  <dt className="font-semibold">Ready</dt>
                  <dd>
                    {evidence.deployment.readyReplicas} of {evidence.deployment.replicas} replicas
                  </dd>
                  <dt className="font-semibold">Memory limit</dt>
                  <dd>
                    {evidence.deployment.containers
                      .map((container) => `${container.name}: ${container.memoryLimit ?? "none"}`)
                      .join(", ") || "none"}
                  </dd>
                </dl>
                {evidence.deployment.revisions.length > 0 && (
                  <ul className="mt-1 flex flex-col gap-1 text-sm" aria-label="Revision history">
                    {evidence.deployment.revisions.map((revision) => (
                      <li key={revision.replicaSet}>
                        Revision {revision.revision}
                        {revision.revision === evidence.deployment?.revision && " (current)"}:{" "}
                        {revision.images.join(", ") || "unknown image"}, {revision.readyReplicas}{" "}
                        of {revision.replicas} ready
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
            {evidence.metrics && (
              <div>
                <h3 className="text-sm font-semibold">Metrics</h3>
                <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
                  <dt className="font-semibold">Memory</dt>
                  <dd>
                    {formatMemoryUse(
                      evidence.metrics.memoryUsageBytes,
                      evidence.metrics.memoryLimitBytes,
                    )}
                  </dd>
                  <dt className="font-semibold">CPU</dt>
                  <dd>{formatMillicores(evidence.metrics.cpuUsageMillicores)}</dd>
                  <dt className="font-semibold">Restarts</dt>
                  <dd>{formatRestartRate(evidence.metrics.restartRatePerMinute)}</dd>
                </dl>
              </div>
            )}
            {evidence.warnings.length > 0 && (
              <ul className="list-disc pl-5 text-sm">
                {evidence.warnings.map((warning) => (
                  <li key={warning}>Note: {warning}</li>
                ))}
              </ul>
            )}
            <div>
              <h3 className="text-sm font-semibold">
                Log tail
                {evidence.logSource === "previous" && " (from the container run that crashed)"}
              </h3>
              <pre className="overflow-x-auto rounded border border-tomb-stone p-2 text-sm whitespace-pre-wrap">
                {evidence.logs || "(no log output)"}
              </pre>
            </div>
            <div>
              <h3 className="text-sm font-semibold">Kubernetes events</h3>
              {evidence.events.length === 0 ? (
                <p className="text-sm">No events.</p>
              ) : (
                <ul className="flex flex-col gap-1 text-sm">
                  {evidence.events.map((event) => (
                    <li key={`${event.reason}-${event.message}`}>
                      <span className="font-semibold">
                        {event.type}: {event.reason}
                      </span>{" "}
                      ×{event.count}: {event.message}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        ) : (
          <p>No evidence has been collected yet.</p>
        )}
      </Section>

      <Section title="Timeline">
        {events.length === 0 ? (
          <p>No events recorded yet.</p>
        ) : (
          <ol className="flex flex-col gap-1 text-sm">
            {events.map((event) => (
              <li key={event.id}>
                <time dateTime={event.createdAt} className="mr-2 text-fog">
                  {formatTime(event.createdAt)}
                </time>
                {describeEvent(event)}
              </li>
            ))}
          </ol>
        )}
      </Section>

      <Section title="Report">
        {incident.report ? (
          <pre className="overflow-x-auto text-sm whitespace-pre-wrap">{incident.report}</pre>
        ) : (
          <p>The report is written when the incident is closed.</p>
        )}
      </Section>
    </div>
  );
}
