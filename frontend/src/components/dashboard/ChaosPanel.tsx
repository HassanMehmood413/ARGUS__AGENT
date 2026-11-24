import { Zap } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { ApiError, listChaos, summonChaos } from "../../api/client";
import { cn } from "../../lib/utils";
import { useLiveResource } from "../../state/useLiveResource";
import type { ChaosRecipe } from "../../types/chaos";
import { BUTTON_QUIET } from "./ui";

interface Outcome {
  ok: boolean;
  text: string;
  /** When the button was pressed (ms): tells one press from the next. */
  at: number;
}

/**
 * How long "Broken. … Watch its grave." stays under a button. After that the
 * grave itself tells the story, and the sentence would be old news.
 */
export const NEWS_MS = 90_000;

/** Seconds left of each button's wait, counted down in the browser. */
function useCountdown(recipes: ChaosRecipe[] | undefined): Record<string, number> {
  const [since, setSince] = useState(() => Date.now());
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    setSince(Date.now());
    setNow(Date.now());
  }, [recipes]);

  const waiting = (recipes ?? []).some((recipe) => recipe.waitSeconds > 0);
  useEffect(() => {
    if (!waiting) {
      return;
    }
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [waiting]);

  const passed = Math.floor((now - since) / 1000);
  return Object.fromEntries(
    (recipes ?? []).map((recipe) => [recipe.app, Math.max(0, recipe.waitSeconds - passed)]),
  );
}

function refusal(cause: unknown): string {
  if (cause instanceof ApiError && cause.status === 401) {
    return "Unlock first: breaking an app needs the access code.";
  }
  return cause instanceof Error ? cause.message : "It could not be broken.";
}

/**
 * Summon chaos (spec phase-5-haunted-ui R4): break a demo app on purpose, then
 * watch Argus find the cause and fix it. Only in the demo on a real cluster.
 */
export function ChaosPanel() {
  const { data, error, reload } = useLiveResource(listChaos);
  const left = useCountdown(data?.recipes);
  const [busy, setBusy] = useState<string | null>(null);
  const [outcomes, setOutcomes] = useState<Record<string, Outcome>>({});

  const timers = useRef<number[]>([]);
  useEffect(
    () => () => {
      for (const timer of timers.current) {
        window.clearTimeout(timer);
      }
    },
    [],
  );

  async function press(recipe: ChaosRecipe) {
    setBusy(recipe.app);
    try {
      const done = await summonChaos(recipe.app);
      const at = Date.now();
      setOutcomes((current) => ({
        ...current,
        [recipe.app]: { ok: true, text: `Broken. ${done.then} Watch its grave.`, at },
      }));
      // Old news goes, unless the button was pressed again meanwhile.
      timers.current.push(
        window.setTimeout(() => {
          setOutcomes((current) => {
            if (current[recipe.app]?.at !== at) {
              return current;
            }
            const { [recipe.app]: _gone, ...rest } = current;
            return rest;
          });
        }, NEWS_MS),
      );
    } catch (cause) {
      setOutcomes((current) => ({
        ...current,
        [recipe.app]: { ok: false, text: refusal(cause), at: Date.now() },
      }));
    } finally {
      setBusy(null);
      reload();
    }
  }

  return (
    <section
      aria-labelledby="chaos-heading"
      className="flex flex-col gap-4 rounded-2xl border border-border bg-paper p-5"
    >
      <div>
        <h2 id="chaos-heading" className="flex items-center gap-2 text-lg font-semibold">
          <Zap aria-hidden="true" className="size-4 text-signal" />
          Summon chaos
        </h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Try it: break a demo app, watch its grave as Argus investigates, and approve the fix
          when it asks.
        </p>
      </div>

      {error && data === null && (
        <p role="alert" className="text-sm">
          The chaos buttons could not be read: {error}.
        </p>
      )}

      {data && (
        <ul className="grid grid-cols-1 gap-3 md:grid-cols-3">
          {data.recipes.map((recipe) => {
            const wait = left[recipe.app] ?? 0;
            const outcome = outcomes[recipe.app];
            return (
              <li
                key={recipe.app}
                className="flex flex-col gap-2 rounded-xl border border-border bg-card p-4"
              >
                <h3 className="font-semibold">{recipe.name}</h3>
                <p className="font-mono text-xs text-faint">{recipe.app}</p>
                <p className="text-sm text-muted-foreground">{recipe.effect}</p>
                <p className="text-sm text-muted-foreground">
                  <span className="text-foreground">Then: </span>
                  {recipe.then}
                </p>
                <button
                  type="button"
                  disabled={busy !== null || wait > 0}
                  onClick={() => void press(recipe)}
                  className={cn(BUTTON_QUIET, "mt-auto disabled:cursor-not-allowed disabled:opacity-50")}
                >
                  {busy === recipe.app
                    ? "Breaking…"
                    : wait > 0
                      ? `Ready again in ${wait} s`
                      : `Break ${recipe.app}`}
                </button>
                {outcome && (
                  <p
                    role={outcome.ok ? "status" : "alert"}
                    className={cn("text-sm", outcome.ok ? "text-foreground" : "text-signal-ink")}
                  >
                    {outcome.text}
                  </p>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
