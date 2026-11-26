import { Stamp, X } from "lucide-react";
import { type FormEvent, useEffect, useId, useRef, useState } from "react";

import { ApiError, postDecision } from "../../api/client";
import { actionLabel, diagnosisSource, targetName, withoutDashes } from "../../lib/format";
import type { Incident } from "../../types/incident";
import { RiskBadge } from "../Badges";
import { ConfidenceMeter } from "./ConfidenceMeter";
import { useDashboardAccount } from "./DashboardAuth";

interface RitualDialogProps {
  incident: Incident;
  /** CONFIDENCE_THRESHOLD, for the meter. */
  threshold: number;
  onClose: () => void;
  /** Called after the backend accepted the decision. */
  onDecided: () => void;
}

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

const FIELD =
  "w-full rounded-xl border border-border bg-background px-3 text-base text-foreground placeholder:text-faint";

/**
 * The ritual: approve or reject a fix that waits for a person (spec
 * phase-5-haunted-ui R2.4). Everything needed to decide is on this one screen:
 * what is wrong, how sure Argus is, what it wants to change and how risky that
 * is. "Seal the ritual" applies the fix, "Banish" changes nothing, and each
 * says so under its name. The keyboard stays inside while it is open and goes
 * back where it was when it closes.
 */
export function RitualDialog({ incident, threshold, onClose, onDecided }: RitualDialogProps) {
  const titleId = useId();
  const descriptionId = useId();
  const reasonId = useId();
  const approverId = useId();
  const approverHintId = useId();
  const dialogRef = useRef<HTMLDivElement>(null);
  const [reason, setReason] = useState("");
  const [approver, setApprover] = useState("");
  const account = useDashboardAccount();
  const readOnly = account?.canApprove === false;
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const diagnosis = incident.diagnosis;

  useEffect(() => {
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const dialog = dialogRef.current;
    dialog?.focus();
    // The page behind stays where it is while the dialog is open.
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
        return;
      }
      if (event.key !== "Tab" || dialog === null) {
        return;
      }
      const items = [...dialog.querySelectorAll<HTMLElement>(FOCUSABLE)];
      const first = items[0];
      const last = items.at(-1);
      if (!first || !last) {
        return;
      }
      const active = document.activeElement;
      if (event.shiftKey && (active === first || active === dialog)) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && active === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.body.style.overflow = overflow;
      opener?.focus();
    };
  }, [onClose]);

  async function decide(approved: boolean) {
    if (readOnly) return;
    if (!account && !approver.trim()) {
      setError("Please give your name: it is recorded with the decision.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await postDecision(incident.id, approved, account ? undefined : approver, reason);
      onDecided();
    } catch (cause) {
      if (cause instanceof ApiError && cause.status === 409) {
        setError("A decision was already recorded for this incident.");
      } else {
        setError(cause instanceof Error ? cause.message : "The decision could not be sent.");
      }
      setSubmitting(false);
    }
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-black/70 backdrop-blur-sm sm:items-center sm:p-4"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) {
          onClose();
        }
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={descriptionId}
        tabIndex={-1}
        className="max-h-[92dvh] w-full max-w-xl overflow-y-auto overscroll-contain rounded-t-3xl border border-border bg-card p-4 wrap-anywhere shadow-2xl shadow-black/60 outline-none sm:rounded-3xl sm:p-6"
      >
        <div className="flex items-start gap-4">
          <span className="grid size-12 shrink-0 place-items-center rounded-full bg-signal text-background">
            <Stamp aria-hidden="true" className="size-5" />
          </span>
          <div className="min-w-0 flex-1">
            <h2 id={titleId} className="text-xl font-semibold">
              Review the fix
            </h2>
            <p id={descriptionId} className="mt-1 text-sm text-muted-foreground">
              For <strong className="font-semibold text-foreground">{targetName(incident)}</strong>{" "}
              in namespace {incident.namespace}.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="-mt-1 -mr-2 grid size-11 shrink-0 cursor-pointer place-items-center rounded-full text-muted-foreground transition-colors duration-150 hover:bg-foreground/5 hover:text-foreground"
          >
            <X aria-hidden="true" className="size-5" />
          </button>
        </div>

        <section className="mt-6 flex flex-col gap-3" aria-label="Diagnosis">
          <h3 className="text-sm font-semibold">What is wrong</h3>
          <p>{diagnosis ? withoutDashes(diagnosis.rootCause) : "No diagnosis is available."}</p>
          {diagnosis && diagnosis.evidenceRefs.length > 0 && (
            <div>
              <h4 className="text-xs font-medium tracking-wider text-faint uppercase">Evidence</h4>
              <ul className="mt-1 list-disc pl-5 text-sm text-muted-foreground">
                {diagnosis.evidenceRefs.map((ref) => (
                  <li key={ref}>{ref}</li>
                ))}
              </ul>
            </div>
          )}
          <ConfidenceMeter confidence={incident.confidence} threshold={threshold} />
          {diagnosis && (
            <p className="text-xs text-faint">Diagnosed by {diagnosisSource(diagnosis)}.</p>
          )}
        </section>

        {incident.heldBack && (
          <p className="mt-5 rounded-xl border border-signal/50 bg-signal-soft p-3 text-sm">
            {incident.heldBack.note}
          </p>
        )}

        <section className="mt-6" aria-label="Proposed fix">
          <h3 className="text-sm font-semibold">What Argus wants to do</h3>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <span className="font-medium">
              {incident.proposedAction ? actionLabel(incident.proposedAction) : "No action"}
            </span>
            {incident.risk && <RiskBadge risk={incident.risk} />}
          </div>
          {diagnosis?.proposedActions.map((fix) => (
            <p key={fix.type} className="mt-1 text-sm text-muted-foreground">
              {withoutDashes(fix.reason)}
            </p>
          ))}
        </section>

        <form className="mt-6 flex flex-col gap-4" onSubmit={onSubmit}>
          {readOnly && (
            <p className="text-sm text-muted-foreground">
              An organization administrator can approve or reject this fix.
            </p>
          )}
          {!account && <div className="flex flex-col gap-1.5">
            <label htmlFor={approverId} className="text-sm font-medium">
              Your name
            </label>
            <input
              id={approverId}
              value={approver}
              onChange={(event) => setApprover(event.target.value)}
              maxLength={80}
              required
              autoComplete="name"
              aria-describedby={approverHintId}
              className={`${FIELD} min-h-11`}
            />
            <p id={approverHintId} className="text-xs text-faint">
              Recorded with the decision and shown in the timeline.
            </p>
          </div>}
          <div className="flex flex-col gap-1.5">
            <label htmlFor={reasonId} className="text-sm font-medium">
              Reason (optional)
            </label>
            <textarea
              id={reasonId}
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              rows={2}
              className={`${FIELD} py-2.5`}
            />
          </div>

          {error && (
            <p role="alert" className="rounded-xl border border-signal/50 p-3 text-sm">
              {error}
            </p>
          )}

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <button
              type="button"
              disabled={submitting || readOnly}
              onClick={() => void decide(true)}
              className="flex min-h-14 cursor-pointer flex-col items-start justify-center rounded-2xl bg-signal px-4 py-2.5 text-left text-background transition-colors duration-150 hover:bg-signal-ink disabled:cursor-wait disabled:opacity-60"
            >
              <span className="font-semibold">Seal the ritual</span>
              <span className="text-sm">Approve: apply this fix</span>
            </button>
            <button
              type="button"
              disabled={submitting || readOnly}
              onClick={() => void decide(false)}
              className="flex min-h-14 cursor-pointer flex-col items-start justify-center rounded-2xl border border-foreground/40 px-4 py-2.5 text-left transition-colors duration-150 hover:bg-foreground/5 disabled:cursor-wait disabled:opacity-60"
            >
              <span className="font-semibold">Banish</span>
              <span className="text-sm text-muted-foreground">Reject: change nothing</span>
            </button>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="min-h-11 cursor-pointer self-center rounded-full px-4 text-sm text-muted-foreground underline-offset-4 hover:text-foreground hover:underline"
          >
            Decide later
          </button>
        </form>
      </div>
    </div>
  );
}
