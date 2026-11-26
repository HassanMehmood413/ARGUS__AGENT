import { ArrowRight } from "lucide-react";
import { Link } from "react-router-dom";

import { DASHBOARD_INCIDENTS } from "../../api/client";
import { formatTime, incidentActivityAt } from "../../lib/format";
import type { Incident } from "../../types/incident";
import { CaseFileList } from "./CaseFileList";

const INTERVALS = 6;
const INTERVAL_MS = 4 * 60 * 60 * 1000;
const RECENT_INCIDENTS = 6;

function ActivityChart({ incidents, now }: { incidents: Incident[]; now: number }) {
  const start = now - INTERVALS * INTERVAL_MS;
  const intervals = Array.from({ length: INTERVALS }, (_, index) => ({
    since: start + index * INTERVAL_MS,
    opened: 0,
    verified: 0,
  }));
  let telegramApprovals = 0;

  function intervalAt(iso: string) {
    const timestamp = Date.parse(iso);
    if (timestamp < start || timestamp > now) return undefined;
    return intervals[Math.min(INTERVALS - 1, Math.floor((timestamp - start) / INTERVAL_MS))];
  }

  for (const incident of incidents) {
    const opened = intervalAt(incident.createdAt);
    if (opened) opened.opened += 1;
    if (incident.status === "resolved" && incident.verification?.outcome === "healthy") {
      const verified = intervalAt(incident.updatedAt);
      if (verified) verified.verified += 1;
    }
    if (incident.decision === "approved" && incident.decidedBy?.endsWith(" (Telegram)") &&
      incident.decidedAt && intervalAt(incident.decidedAt)) {
      telegramApprovals += 1;
    }
  }

  const opened = intervals.reduce((total, interval) => total + interval.opened, 0);
  const verified = intervals.reduce((total, interval) => total + interval.verified, 0);
  const peak = Math.max(1, ...intervals.flatMap((interval) => [interval.opened, interval.verified]));

  return (
    <figure className="min-w-0 rounded-2xl border border-border bg-card px-4 py-4 sm:px-5">
      <figcaption className="text-sm font-semibold">Last 24 hours</figcaption>
      <ul className="mt-4 grid grid-cols-3 gap-2 sm:gap-4">
        <li className="text-xs text-muted-foreground sm:text-sm">
          <span className="block text-2xl font-semibold tabular-nums text-signal-ink">{opened}</span>
          Issues opened
        </li>
        <li className="text-xs text-muted-foreground sm:text-sm">
          <span className="block text-2xl font-semibold tabular-nums text-foreground">{verified}</span>
          Fixes verified
        </li>
        <li className="text-xs text-muted-foreground sm:text-sm">
          <span className="block text-2xl font-semibold tabular-nums text-foreground">{telegramApprovals}</span>
          Telegram approvals
        </li>
      </ul>
      <ul aria-label="Incidents and verified fixes in four-hour intervals" className="mt-4 grid grid-cols-6 gap-2 sm:gap-3">
        {intervals.map(({ since, opened: issues, verified: fixes }) => {
          const period = formatTime(new Date(since).toISOString());
          const label = `${period}, ${issues} opened, ${fixes} verified`;
          return (
            <li key={since} title={label} className="flex h-20 items-end justify-center gap-1 rounded-lg bg-foreground/5 px-1.5 sm:gap-2 sm:px-3">
              <span className="sr-only">{label}</span>
              <span aria-hidden="true" className="w-full max-w-6 rounded-t bg-signal" style={{ height: `${issues / peak * 100}%` }} />
              <span aria-hidden="true" className="w-full max-w-6 rounded-t bg-foreground/70" style={{ height: `${fixes / peak * 100}%` }} />
            </li>
          );
        })}
      </ul>
      <div aria-hidden="true" className="mt-2 flex justify-between text-xs text-muted-foreground">
        <span>24h ago</span><span>12h ago</span><span>Now</span>
      </div>
      {incidents.length === DASHBOARD_INCIDENTS && (
        <p className="mt-3 text-xs text-muted-foreground">Based on the newest {DASHBOARD_INCIDENTS} incidents.</p>
      )}
    </figure>
  );
}

export function IncidentActivity({ incidents, error, loading }: {
  incidents: Incident[];
  error: string | null;
  loading: boolean;
}) {
  const recent = [...incidents]
    .sort((first, second) => Date.parse(incidentActivityAt(second)) - Date.parse(incidentActivityAt(first)))
    .slice(0, RECENT_INCIDENTS);

  return (
    <section aria-labelledby="latest-heading" className="flex flex-col gap-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="latest-heading" className="text-lg font-semibold">Recent issues and fixes</h2>
        <Link to="/incidents" className="inline-flex min-h-11 items-center gap-1 text-sm font-medium text-signal-ink hover:underline">
          View all issues and fixes <ArrowRight aria-hidden="true" className="size-4" />
        </Link>
      </div>
      {error && (
        <p role="alert" className="rounded-2xl border border-foreground/20 bg-card p-4 text-sm">
          Incidents could not be loaded: {error}.
        </p>
      )}
      {!loading && (!error || recent.length > 0) && <ActivityChart incidents={incidents} now={Date.now()} />}
      {recent.length > 0 && (
        <div className="rounded-2xl border border-border bg-card p-2">
          <CaseFileList incidents={recent} showActivity />
        </div>
      )}
      {!loading && !error && recent.length === 0 && (
        <p className="text-muted-foreground">
          No incidents yet. Argus will list detected issues and fixes here.{" "}
          <Link to="/setup" className="font-medium text-signal-ink hover:underline">Check your cluster connection</Link>.
        </p>
      )}
    </section>
  );
}
