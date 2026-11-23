import { formatClock, formatTime, withoutDashes } from "../../lib/format";
import { cn } from "../../lib/utils";
import type { IncidentEvent } from "../../types/incident";
import { describeEvent, type EventWeight, eventWeight } from "./timelineText";

const DOT: Record<EventWeight, string> = {
  attention: "bg-signal",
  turn: "bg-foreground",
  step: "bg-faint",
};

/** Everything that happened to the incident, oldest first, with times (spec R2.3). */
export function Timeline({ events }: { events: IncidentEvent[] }) {
  if (events.length === 0) {
    return <p className="text-sm text-muted-foreground">No events recorded yet.</p>;
  }
  return (
    <ol className="relative flex flex-col gap-4">
      <span aria-hidden="true" className="absolute top-2 bottom-2 left-[4.5px] w-px bg-border" />
      {events.map((event) => {
        const weight = eventWeight(event.type);
        return (
          <li key={event.id} className="relative pl-6">
            <span
              aria-hidden="true"
              className={cn(
                "absolute top-1.5 left-0 size-2.5 rounded-full ring-4 ring-card",
                DOT[weight],
              )}
            />
            <p
              className={cn(
                "text-sm break-words",
                weight === "step" ? "text-muted-foreground" : "text-foreground",
              )}
            >
              {withoutDashes(describeEvent(event))}
            </p>
            <time
              dateTime={event.createdAt}
              title={formatTime(event.createdAt)}
              className="text-xs text-faint tabular-nums"
            >
              {formatClock(event.createdAt)}
            </time>
          </li>
        );
      })}
    </ol>
  );
}
