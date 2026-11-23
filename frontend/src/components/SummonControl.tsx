import { type FormEvent, useId, useState } from "react";

import { summonIncident } from "../api/client";
import { SCENARIOS } from "../lib/format";
import { cn } from "../lib/utils";
import type { Scenario } from "../types/incident";
import { BUTTON_QUIET } from "./dashboard/ui";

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
      className="flex flex-col gap-3 rounded-2xl border border-border bg-card p-5"
      aria-label="Summon test incident"
    >
      <div>
        <h2 className="text-lg font-semibold">Test Argus</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Start an investigation of a demo app by hand, as an alert would.
        </p>
      </div>
      <div className="flex flex-wrap items-end gap-3">
        <div className="flex flex-col gap-1.5">
          <label htmlFor={selectId} className="text-sm font-medium">
            Scenario
          </label>
          <select
            id={selectId}
            value={scenario}
            onChange={(event) => setScenario(event.target.value as Scenario)}
            className="min-h-11 cursor-pointer rounded-full border border-border bg-background px-4 text-base text-foreground"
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
          className={cn(BUTTON_QUIET, "disabled:cursor-wait disabled:opacity-50")}
        >
          {busy ? "Summoning…" : "Summon test incident"}
        </button>
      </div>
      <p className="text-sm text-muted-foreground">{hint}</p>
      {error && (
        <p role="alert" className="rounded-xl border border-foreground/20 p-3 text-sm">
          {error}
        </p>
      )}
    </form>
  );
}
