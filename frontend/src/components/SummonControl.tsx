import { type FormEvent, useId, useState } from "react";

import { summonIncident } from "../api/client";
import { SCENARIOS } from "../lib/format";
import type { Scenario } from "../types/incident";

interface SummonControlProps {
  /** Called after the backend accepted the new incident. */
  onSummoned: () => void;
}

/**
 * "Summon test incident": start an investigation for a fake scenario, so the
 * whole flow can be seen without a cluster (spec R8.10).
 */
export function SummonControl({ onSummoned }: SummonControlProps) {
  const selectId = useId();
  const [scenario, setScenario] = useState<Scenario>("crash_loop");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const hint = SCENARIOS.find((item) => item.value === scenario)?.hint ?? "";

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await summonIncident(scenario);
      onSummoned();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "The incident could not be created.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      onSubmit={(event) => void onSubmit(event)}
      className="flex flex-col gap-2 rounded-lg border border-tomb-stone p-4"
      aria-label="Summon test incident"
    >
      <div className="flex flex-wrap items-end gap-3">
        <div className="flex flex-col gap-1">
          <label htmlFor={selectId} className="text-sm font-semibold">
            Scenario
          </label>
          <select
            id={selectId}
            value={scenario}
            onChange={(event) => setScenario(event.target.value as Scenario)}
            className="rounded border border-tomb-stone bg-night-sky p-2"
          >
            {SCENARIOS.map((item) => (
              <option key={item.value} value={item.value}>
                {item.label}
              </option>
            ))}
          </select>
        </div>
        <button
          type="submit"
          disabled={busy}
          className="rounded border border-ghost-white bg-ghost-white px-4 py-2 font-semibold text-night-sky disabled:opacity-50"
        >
          {busy ? "Summoning…" : "Summon test incident"}
        </button>
      </div>
      <p className="text-sm text-fog">{hint}</p>
      {error && (
        <p role="alert" className="rounded border border-blood-moon p-2 text-sm">
          {error}
        </p>
      )}
    </form>
  );
}
