import { ArrowRight, ShieldAlert, Stamp } from "lucide-react";
import { useMemo } from "react";
import { Link } from "react-router-dom";

import { usePageTitle } from "../../lib/usePageTitle";
import { cn } from "../../lib/utils";
import { useIncidents } from "../../state/IncidentsProvider";
import { useApps } from "../../state/useApps";
import type { AppGrave, NamespaceProblem } from "../../types/apps";
import type { Health } from "../../types/incident";
import { CaseFileList } from "./CaseFileList";
import { ChaosPanel } from "./ChaosPanel";
import { Grave } from "./Grave";
import { type GraveGroup, groupOf } from "./graveLook";
import { Legend } from "./Legend";
import { BUTTON_PRIMARY } from "./ui";

/** How many case files the graveyard lists under the graves. */
const LATEST_CASE_FILES = 6;

type Counts = Record<GraveGroup, number>;

function countGroups(apps: AppGrave[]): Counts {
  const counts: Counts = { needsYou: 0, atWork: 0, broken: 0, calm: 0 };
  for (const app of apps) {
    counts[groupOf(app.state)] += 1;
  }
  return counts;
}

function apps(count: number): string {
  return count === 1 ? "1 app" : `${count} apps`;
}

/** The answer to "does anything need me?" in one sentence (R1 user story). */
function verdict(counts: Counts, total: number): string {
  if (total === 0) {
    return "No apps to watch yet.";
  }
  if (counts.needsYou > 0) {
    return `${apps(counts.needsYou)} ${counts.needsYou === 1 ? "needs" : "need"} you.`;
  }
  if (counts.atWork > 0) {
    return `Argus is working on ${apps(counts.atWork)}. Nothing needs you.`;
  }
  if (counts.broken > 0) {
    const them = counts.broken === 1 ? "it" : "them";
    return `${apps(counts.broken)} ${counts.broken === 1 ? "is" : "are"} broken. No alert about ${them} has reached Argus yet.`;
  }
  return "All quiet: every app is healthy.";
}

/** Where the data comes from, in words. */
function context(health: Health | null): string | null {
  if (health === null) {
    return null;
  }
  const watching = health.watchedNamespaces.length
    ? `Watching ${health.watchedNamespaces.join(", ")}`
    : "Watching no namespace";
  const data = health.kubernetesMode === "real" ? "read from the cluster" : "built-in demo apps";
  const diagnosis = health.llmModel
    ? `Diagnosis by ${health.llmModel}.`
    : "Diagnosis by the built-in rules: no LLM is called.";
  return `${watching}, ${data}. ${diagnosis}`;
}

function Summary({ counts, total }: { counts: Counts; total: number }) {
  const items = [
    { label: "Apps", value: total, signal: false },
    { label: "Need you", value: counts.needsYou, signal: counts.needsYou > 0 },
    { label: "Argus at work", value: counts.atWork, signal: false },
    { label: "Broken", value: counts.broken, signal: false },
  ];
  return (
    <dl className="grid grid-cols-2 gap-px overflow-hidden rounded-2xl border border-border bg-border sm:grid-cols-4">
      {items.map((item) => (
        <div key={item.label} className="bg-card px-4 py-3">
          <dt className="text-sm text-muted-foreground">{item.label}</dt>
          <dd
            className={cn(
              "mt-1 text-3xl font-semibold tabular-nums",
              item.signal ? "text-signal" : "text-foreground",
            )}
          >
            {item.value}
          </dd>
        </div>
      ))}
    </dl>
  );
}

function ApprovalStrip({
  waiting,
  onReview,
}: {
  waiting: AppGrave[];
  onReview: (incidentId: string) => void;
}) {
  return (
    <section
      aria-labelledby="approval-heading"
      className="rounded-2xl border border-signal bg-signal-soft p-4"
    >
      <h2
        id="approval-heading"
        className="flex items-center gap-2 text-sm font-semibold text-signal-ink"
      >
        <Stamp aria-hidden="true" className="size-4" />
        Waiting for your approval
      </h2>
      <ul className="mt-3 flex flex-col gap-3">
        {waiting.map((app) => (
          <li
            key={`${app.namespace}/${app.name}`}
            className="flex flex-wrap items-center justify-between gap-3"
          >
            <p className="min-w-0 text-sm">
              <span className="font-semibold">{app.name}</span>: {app.detail}
            </p>
            {app.incident && (
              <button
                type="button"
                onClick={() => app.incident && onReview(app.incident.id)}
                className={BUTTON_PRIMARY}
              >
                Review fix <span className="sr-only">for {app.name}</span>
              </button>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

function Problems({ problems }: { problems: NamespaceProblem[] }) {
  return (
    <section
      aria-labelledby="problems-heading"
      className="rounded-2xl border border-foreground/20 bg-card p-4"
    >
      <h2 id="problems-heading" className="flex items-center gap-2 text-sm font-semibold">
        <ShieldAlert aria-hidden="true" className="size-4 text-signal" />
        {problems.length === 1 ? "A namespace Argus cannot read" : "Namespaces Argus cannot read"}
      </h2>
      <ul className="mt-2 flex flex-col gap-1.5 text-sm">
        {problems.map((problem) => (
          <li key={problem.namespace}>
            <span className="font-mono">{problem.namespace}</span>
            <span className="text-muted-foreground">: {problem.message}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

function GraveRows({
  graves,
  onReview,
}: {
  graves: AppGrave[];
  onReview: (incidentId: string) => void;
}) {
  // Grouped by namespace, in the order the backend lists them.
  const byNamespace = useMemo(() => {
    const groups = new Map<string, AppGrave[]>();
    for (const app of graves) {
      const list = groups.get(app.namespace) ?? [];
      list.push(app);
      groups.set(app.namespace, list);
    }
    return [...groups];
  }, [graves]);

  return (
    <>
      {byNamespace.map(([namespace, list]) => (
        <section key={namespace} aria-labelledby={`namespace-${namespace}`}>
          <h2 id={`namespace-${namespace}`} className="flex items-baseline gap-2">
            <span className="text-sm text-faint">Namespace</span>
            <span className="font-mono text-base font-medium">{namespace}</span>
            <span className="text-sm text-faint">{apps(list.length)}</span>
          </h2>
          <ul className="mt-4 grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {list.map((app) => (
              <li key={app.name}>
                <Grave app={app} onReview={onReview} />
              </li>
            ))}
          </ul>
        </section>
      ))}
    </>
  );
}

function Placeholders() {
  return (
    <ul aria-hidden="true" className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
      {[0, 1, 2].map((key) => (
        <li key={key} className="grave-arch h-60 border border-border bg-card/60" />
      ))}
    </ul>
  );
}

/**
 * The graveyard (spec phase-5-haunted-ui R1): one grave per app, what needs you
 * first, the legend always beside them, and the latest case files below.
 */
export function Graveyard() {
  const { data, error, loading } = useApps();
  const { incidents, error: caseFilesError, openApproval, health } = useIncidents();

  const graves = data?.apps ?? [];
  const counts = useMemo(() => countGroups(graves), [graves]);
  // A waiting approval shows in the tab, like an unread count.
  usePageTitle(counts.needsYou > 0 ? `(${counts.needsYou}) The graveyard` : "The graveyard");
  const waiting = graves.filter((app) => app.state === "awaiting_approval" && app.incident);
  const problems = data?.problems ?? [];
  const where = context(health);

  return (
    <div className="flex flex-col gap-8">
      <header className="flex flex-col gap-2">
        <h1 className="font-serif text-4xl tracking-tight italic sm:text-5xl">The graveyard</h1>
        <p role="status" className="text-lg text-foreground">
          {data === null
            ? loading
              ? "Reading the cluster…"
              : "The graveyard could not be read."
            : verdict(counts, graves.length)}
        </p>
        {where && <p className="text-sm text-faint">{where}</p>}
      </header>

      <div className="grid grid-cols-1 gap-8 lg:grid-cols-[minmax(0,1fr)_16rem]">
        <div className="flex min-w-0 flex-col gap-8">
          {data !== null && <Summary counts={counts} total={graves.length} />}

          {error && (
            <p role="alert" className="rounded-2xl border border-foreground/20 bg-card p-4 text-sm">
              {data === null
                ? `The graveyard could not be read: ${error}. Argus tries again every 10 seconds.`
                : `Could not refresh the graveyard: ${error}. These graves are from the last good read.`}
            </p>
          )}

          {waiting.length > 0 && <ApprovalStrip waiting={waiting} onReview={openApproval} />}
          {health?.demoMode && health.kubernetesMode === "real" && <ChaosPanel />}
          {problems.length > 0 && <Problems problems={problems} />}

          {data === null && loading && <Placeholders />}
          {data !== null && graves.length === 0 && problems.length === 0 && (
            <p className="rounded-2xl border border-border bg-card p-6 text-muted-foreground">
              No apps here yet. Deploy one in a watched namespace, or watch another namespace
              with <span className="font-mono text-foreground">WATCHED_NAMESPACES</span>.
            </p>
          )}
          <GraveRows graves={graves} onReview={openApproval} />

          <section aria-labelledby="latest-heading" className="flex flex-col gap-3">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h2 id="latest-heading" className="text-lg font-semibold">
                Latest case files
              </h2>
              <Link
                to="/incidents"
                className="inline-flex min-h-11 items-center gap-1 text-sm font-medium text-signal-ink hover:underline"
              >
                All case files <ArrowRight aria-hidden="true" className="size-4" />
              </Link>
            </div>
            {caseFilesError && (
              <p
                role="alert"
                className="rounded-2xl border border-foreground/20 bg-card p-4 text-sm"
              >
                The case files could not be read: {caseFilesError}.
              </p>
            )}
            {incidents.length > 0 ? (
              <div className="rounded-2xl border border-border bg-card p-2">
                <CaseFileList incidents={incidents.slice(0, LATEST_CASE_FILES)} />
              </div>
            ) : (
              !caseFilesError && (
                <p className="text-muted-foreground">
                  No case files yet. When an alert reaches Argus, its investigation is written up
                  here. To see one now,{" "}
                  <Link to="/setup" className="font-medium text-signal-ink hover:underline">
                    test Argus in the Summoning Circle
                  </Link>
                  .
                </p>
              )
            )}
          </section>
        </div>

        <Legend className="lg:sticky lg:top-24 lg:self-start" />
      </div>
    </div>
  );
}
