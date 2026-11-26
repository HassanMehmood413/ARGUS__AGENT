import { memo, useId } from "react";
import { Link } from "react-router-dom";

import { cn } from "../../lib/utils";
import type { AppGrave } from "../../types/apps";
import type { Severity } from "../../types/incident";
import { FOG_OPACITY, GRAVE_LOOK, type GraveTone, TONE_ICON, TONE_WORDS } from "./graveLook";
import { OwlEyes } from "./OwlEyes";
import { BUTTON_PRIMARY, BUTTON_QUIET } from "./ui";

interface GraveProps {
  app: AppGrave;
  /** Open the approval dialog for this incident. */
  onReview: (incidentId: string) => void;
}

const CARD_BORDER: Record<GraveTone, string> = {
  calm: "border-border",
  active: "border-border",
  attention: "border-signal",
  broken: "border-foreground/20",
};

function Fog({ severity }: { severity: Severity }) {
  return (
    <div
      aria-hidden="true"
      data-testid="grave-fog"
      data-severity={severity}
      className={cn("pointer-events-none absolute inset-0 -z-10", FOG_OPACITY[severity])}
    >
      <div className="grave-fog animate-fog-drift" />
    </div>
  );
}

/**
 * One app as a tombstone (spec phase-5-haunted-ui R1.2): its name, its state as
 * an icon and words, and one line of detail. A grave waiting for approval
 * offers "Review fix" on itself (R1.4); a grave with an incident links to it.
 */
export const Grave = memo(function Grave({ app, onReview }: GraveProps) {
  const look = GRAVE_LOOK[app.state];
  const Icon = look.icon;
  const tone = look.tone;
  const nameId = useId();
  const incident = app.incident;

  return (
    <article
      aria-labelledby={nameId}
      data-state={app.state}
      data-tone={tone}
      className={cn(
        "grave-arch relative isolate flex h-full min-h-60 flex-col items-center overflow-hidden border bg-card px-5 pt-10 pb-5 text-center",
        CARD_BORDER[tone],
      )}
    >
      {tone === "broken" && <Fog severity={app.severity ?? "high"} />}
      {app.state === "not_responding" && (
        <div aria-hidden="true" data-testid="grave-frost" className="grave-frost -z-10" />
      )}
      {tone === "active" && <OwlEyes className="absolute top-3.5 left-1/2 -translate-x-1/2" />}

      <span
        className={cn("relative grid size-14 shrink-0 place-items-center rounded-full", TONE_ICON[tone])}
      >
        {tone === "active" && <span aria-hidden="true" className="grave-ring animate-ring-turn" />}
        <Icon aria-hidden="true" className="size-6" strokeWidth={1.75} />
      </span>

      <h3 id={nameId} className="mt-4 text-base leading-tight font-semibold break-words">
        {app.name}
      </h3>
      <p className={cn("mt-1 text-sm font-medium", TONE_WORDS[tone])}>{look.words}</p>
      <p className="mt-2 text-sm leading-snug text-muted-foreground">{app.detail}</p>

      {incident && (
        <div className="mt-auto flex flex-wrap justify-center gap-2 pt-5">
          {app.state === "awaiting_approval" && (
            <button type="button" onClick={() => onReview(incident.id)} className={BUTTON_PRIMARY}>
              Review fix <span className="sr-only">for {app.name}</span>
            </button>
          )}
          <Link to={`/incidents/${incident.id}`} className={BUTTON_QUIET}>
            View incident <span className="sr-only">for {app.name}</span>
          </Link>
        </div>
      )}
    </article>
  );
});
