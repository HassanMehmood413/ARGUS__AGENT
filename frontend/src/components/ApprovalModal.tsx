import { type FormEvent, useEffect, useId, useRef, useState } from "react";

import { ApiError, getApproverName, postDecision } from "../api/client";
import { actionLabel, formatConfidence, targetName } from "../lib/format";
import type { Incident, Risk } from "../types/incident";
import { RiskBadge } from "./Badges";

interface ApprovalModalProps {
  incident: Incident;
  onClose: () => void;
  /** Called after the decision was accepted by the backend. */
  onDecided: () => void;
}

/**
 * "Seal the Ritual": approve or reject a fix that needs a human.
 *
 * Everything needed to decide is on this one screen: what is wrong, the
 * evidence for it, what Argus wants to change, and how risky that is. Plain
 * styling in this phase (spec R8.6).
 */
export function ApprovalModal({ incident, onClose, onDecided }: ApprovalModalProps) {
  const titleId = useId();
  const reasonId = useId();
  const approverId = useId();
  const dialogRef = useRef<HTMLDivElement>(null);
  const [reason, setReason] = useState("");
  const [approver, setApprover] = useState(getApproverName);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const diagnosis = incident.diagnosis;
  const risk: Risk | null = incident.risk;

  // Move keyboard focus into the dialog when it opens, and close on Escape.
  useEffect(() => {
    dialogRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  async function decide(approved: boolean) {
    if (!approver.trim()) {
      setError("Please give your name: it is recorded with the decision.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await postDecision(incident.id, approved, approver, reason);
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
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className="max-h-full w-full max-w-xl overflow-y-auto rounded-lg border border-tomb-stone bg-night-sky p-6"
      >
        <h2 id={titleId} className="text-xl font-bold">
          Seal the Ritual
        </h2>
        <p className="text-sm text-fog">
          Approve or reject the fix for <strong>{targetName(incident)}</strong> in namespace{" "}
          {incident.namespace}.
        </p>

        <section className="mt-4" aria-label="Diagnosis">
          <h3 className="font-semibold">What is wrong</h3>
          <p>{diagnosis?.rootCause ?? "No diagnosis is available."}</p>
          {diagnosis && diagnosis.evidenceRefs.length > 0 && (
            <>
              <h4 className="mt-2 text-sm font-semibold">Evidence</h4>
              <ul className="list-disc pl-5 text-sm">
                {diagnosis.evidenceRefs.map((ref) => (
                  <li key={ref}>{ref}</li>
                ))}
              </ul>
            </>
          )}
          <p className="mt-2 text-sm text-fog">
            Confidence: {formatConfidence(incident.confidence)}
          </p>
        </section>

        {incident.heldBack && (
          <p className="mt-4 rounded border border-ghost-white p-2 text-sm">
            {incident.heldBack.note}
          </p>
        )}

        <section className="mt-4" aria-label="Proposed fix">
          <h3 className="font-semibold">Proposed fix</h3>
          <div className="flex flex-wrap items-center gap-2">
            <span>
              {incident.proposedAction ? actionLabel(incident.proposedAction) : "No action"}
            </span>
            {risk && <RiskBadge risk={risk} />}
          </div>
          {diagnosis?.proposedActions.map((fix) => (
            <p key={fix.type} className="mt-1 text-sm">
              {fix.reason}
            </p>
          ))}
        </section>

        <form className="mt-4 flex flex-col gap-3" onSubmit={onSubmit}>
          <label htmlFor={approverId} className="text-sm font-semibold">
            Your name
          </label>
          <input
            id={approverId}
            value={approver}
            onChange={(event) => setApprover(event.target.value)}
            maxLength={80}
            required
            autoComplete="name"
            className="rounded border border-tomb-stone bg-night-sky p-2"
          />
          <p className="-mt-2 text-xs text-fog">
            Recorded with the decision and shown in the timeline.
          </p>
          <label htmlFor={reasonId} className="text-sm font-semibold">
            Reason (optional)
          </label>
          <textarea
            id={reasonId}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            rows={2}
            className="rounded border border-tomb-stone bg-night-sky p-2"
          />

          {error && (
            <p role="alert" className="rounded border border-blood-moon p-2 text-sm">
              {error}
            </p>
          )}

          <div className="flex flex-wrap gap-3">
            <button
              type="button"
              disabled={submitting}
              onClick={() => void decide(true)}
              className="rounded border border-grave-moss bg-grave-moss px-4 py-2 text-left font-semibold disabled:opacity-50"
            >
              Seal the Ritual ✦
              <span className="block text-sm font-normal">Approve: apply this fix</span>
            </button>
            <button
              type="button"
              disabled={submitting}
              onClick={() => void decide(false)}
              className="rounded border border-blood-moon px-4 py-2 text-left font-semibold disabled:opacity-50"
            >
              Banish
              <span className="block text-sm font-normal">Reject: change nothing</span>
            </button>
            <button
              type="button"
              onClick={onClose}
              className="ml-auto rounded border border-tomb-stone px-4 py-2"
            >
              Decide later
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
