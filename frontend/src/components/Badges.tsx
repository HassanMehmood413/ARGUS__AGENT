import { RISK_LABEL, STATUS_LABEL } from "../lib/format";
import type { IncidentStatus, Risk } from "../types/incident";

const STATUS_STYLE: Record<IncidentStatus, string> = {
  pending: "border-tomb-stone text-ghost-white",
  investigating: "border-fog text-ghost-white",
  awaiting_approval: "border-ghost-white bg-ghost-white text-night-sky",
  fixing: "border-fog bg-tomb-stone text-ghost-white",
  verifying: "border-grave-moss text-ghost-white",
  resolved: "border-grave-moss bg-grave-moss text-ghost-white",
  rejected: "border-tomb-stone text-ghost-white",
  escalated: "border-dashed border-ghost-white text-ghost-white",
  failed: "border-blood-moon bg-blood-moon text-ghost-white",
};

/** Incident status as text in a box. The words carry the meaning, not the colour. */
export function StatusBadge({ status }: { status: IncidentStatus }) {
  return (
    <span
      className={`inline-block rounded border px-2 py-0.5 text-sm font-semibold ${STATUS_STYLE[status]}`}
    >
      {STATUS_LABEL[status]}
    </span>
  );
}

const RISK_STYLE: Record<Risk, string> = {
  low: "border-grave-moss bg-grave-moss text-ghost-white",
  medium: "border-ghost-white text-ghost-white",
  high: "border-blood-moon bg-blood-moon text-ghost-white",
};

export function RiskBadge({ risk }: { risk: Risk }) {
  return (
    <span
      className={`inline-block rounded border px-2 py-0.5 text-sm font-semibold ${RISK_STYLE[risk]}`}
    >
      {RISK_LABEL[risk]}
    </span>
  );
}
