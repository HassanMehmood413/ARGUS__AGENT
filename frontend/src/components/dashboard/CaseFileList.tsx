import { ChevronRight } from "lucide-react";
import { memo } from "react";
import { Link } from "react-router-dom";

import { actionLabel, formatTime, incidentActivityAt, STATUS_LABEL, targetName } from "../../lib/format";
import { cn } from "../../lib/utils";
import type { Incident } from "../../types/incident";
import { STATUS_LOOK, TONE_ICON } from "./graveLook";

const CaseFileRow = memo(function CaseFileRow({
  incident,
  showActivity,
}: {
  incident: Incident;
  showActivity: boolean;
}) {
  const look = STATUS_LOOK[incident.status];
  const Icon = look.icon;
  const dryRun = incident.status === "resolved" && incident.actions.length > 0 &&
    incident.actions.every((action) => action.status === "dry_run");
  const verified = incident.status === "resolved" && incident.verification?.outcome === "healthy";
  const timestamp = showActivity ? incidentActivityAt(incident) : incident.createdAt;
  const action = incident.status === "awaiting_approval"
    ? incident.proposedAction
    : incident.actions.find((item) => item.status === "applied")?.name;
  return (
    <li>
      <Link
        to={`/incidents/${incident.id}`}
        className="grid min-h-14 grid-cols-[2rem_minmax(0,1fr)_1rem] items-center gap-x-3 gap-y-1 rounded-lg px-3 py-2 transition-colors duration-150 hover:bg-foreground/5 sm:grid-cols-[2rem_minmax(0,1fr)_auto_1rem]"
      >
        <span
          className={cn("row-span-2 grid size-8 place-items-center rounded-full sm:row-span-1", TONE_ICON[look.tone])}
        >
          <Icon aria-hidden="true" className="size-4" strokeWidth={1.75} />
        </span>
        <span className="min-w-0">
          <span className="block font-medium">{targetName(incident)}</span>
          <span className="block text-sm text-muted-foreground">
            {dryRun ? "Dry run complete" : verified ? "Fix verified" : STATUS_LABEL[incident.status]}
            <span aria-hidden="true"> · </span>
            <span className="sr-only">, in namespace</span> {incident.namespace}
          </span>
          {showActivity && (
            <>
              {incident.diagnosis?.rootCause && (
                <span className="mt-1 block line-clamp-2 text-sm text-muted-foreground">
                  {incident.diagnosis.rootCause}
                </span>
              )}
              {action && (
                <span className="mt-1 block text-sm font-medium">
                  {incident.status === "awaiting_approval" ? "Proposed fix" : "Applied fix"} · {actionLabel(action)}
                </span>
              )}
              {incident.decision && incident.decidedBy?.endsWith(" (Telegram)") && (
                <span className="mt-1 block text-sm font-medium">
                  {incident.decision === "approved" ? "Approved" : "Rejected"} via Telegram
                </span>
              )}
            </>
          )}
        </span>
        <time dateTime={timestamp} className="col-start-2 row-start-2 text-sm text-faint sm:col-start-3 sm:row-start-1">
          {formatTime(timestamp)}
        </time>
        <ChevronRight aria-hidden="true" className="col-start-3 row-span-2 row-start-1 size-4 text-faint sm:col-start-4 sm:row-span-1" />
      </Link>
    </li>
  );
});

/** Case files, newest first: each a link to the full story of one incident. */
export function CaseFileList({
  incidents,
  showActivity = false,
}: {
  incidents: Incident[];
  showActivity?: boolean;
}) {
  return (
    <ul className="flex flex-col divide-y divide-border">
      {incidents.map((incident) => (
        <CaseFileRow key={incident.id} incident={incident} showActivity={showActivity} />
      ))}
    </ul>
  );
}
