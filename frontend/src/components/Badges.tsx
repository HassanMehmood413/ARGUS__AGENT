import { ShieldAlert, ShieldCheck, ShieldHalf } from "lucide-react";

import { RISK_LABEL, STATUS_LABEL } from "../lib/format";
import { cn } from "../lib/utils";
import type { IncidentStatus, Risk } from "../types/incident";
import { STATUS_LOOK, type GraveTone } from "./dashboard/graveLook";

const PILL = "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium";

const TONE_PILL: Record<GraveTone, string> = {
  calm: "border-border text-muted-foreground",
  active: "border-signal/40 text-signal-ink",
  attention: "border-signal bg-signal text-background",
  broken: "border-foreground/30 text-foreground",
};

/** An incident's status: its icon and its words. The words carry the meaning. */
export function StatusBadge({ status }: { status: IncidentStatus }) {
  const look = STATUS_LOOK[status];
  const Icon = look.icon;
  return (
    <span className={cn(PILL, TONE_PILL[look.tone])}>
      <Icon aria-hidden="true" className="size-3.5" />
      {STATUS_LABEL[status]}
    </span>
  );
}

const RISK_LOOK: Record<Risk, { icon: typeof ShieldCheck; className: string }> = {
  low: { icon: ShieldCheck, className: "border-border text-muted-foreground" },
  medium: { icon: ShieldHalf, className: "border-foreground/40 text-foreground" },
  high: { icon: ShieldAlert, className: "border-signal text-signal-ink" },
};

/** How risky a fix is, from the registry of actions, in words. */
export function RiskBadge({ risk }: { risk: Risk }) {
  const look = RISK_LOOK[risk];
  const Icon = look.icon;
  return (
    <span className={cn(PILL, look.className)}>
      <Icon aria-hidden="true" className="size-3.5" />
      {RISK_LABEL[risk]}
    </span>
  );
}
