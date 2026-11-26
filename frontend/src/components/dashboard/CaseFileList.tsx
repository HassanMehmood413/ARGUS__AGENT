import { ChevronRight } from "lucide-react";
import { memo, useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { STATUS_LABEL, targetName, timeAgo } from "../../lib/format";
import { cn } from "../../lib/utils";
import type { Incident } from "../../types/incident";
import { STATUS_LOOK, TONE_ICON } from "./graveLook";

/** The time, moved on once a minute, so "now" becomes "1 minute ago" by itself. */
function useMinuteClock(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 60_000);
    return () => window.clearInterval(timer);
  }, []);
  return now;
}

const CaseFileRow = memo(function CaseFileRow({
  incident,
  now,
}: {
  incident: Incident;
  now: number;
}) {
  const look = STATUS_LOOK[incident.status];
  const Icon = look.icon;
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
            {STATUS_LABEL[incident.status]}
            <span aria-hidden="true"> · </span>
            <span className="sr-only">, in namespace</span> {incident.namespace}
          </span>
        </span>
        <time dateTime={incident.createdAt} className="col-start-2 row-start-2 text-sm text-faint sm:col-start-3 sm:row-start-1">
          {timeAgo(incident.createdAt, now)}
        </time>
        <ChevronRight aria-hidden="true" className="col-start-3 row-span-2 row-start-1 size-4 text-faint sm:col-start-4 sm:row-span-1" />
      </Link>
    </li>
  );
});

/** Case files, newest first: each a link to the full story of one incident. */
export function CaseFileList({ incidents }: { incidents: Incident[] }) {
  const now = useMinuteClock();
  return (
    <ul className="flex flex-col divide-y divide-border">
      {incidents.map((incident) => (
        <CaseFileRow key={incident.id} incident={incident} now={now} />
      ))}
    </ul>
  );
}
