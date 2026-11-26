import { Radio, ShieldAlert, Stamp } from "lucide-react";
import { useMemo } from "react";

import { formatTime } from "../../lib/format";
import { usePageTitle } from "../../lib/usePageTitle";
import { cn } from "../../lib/utils";
import { useIncidents } from "../../state/IncidentsProvider";
import { useApps } from "../../state/useApps";
import type { AppGrave, AppsResponse, NamespaceProblem } from "../../types/apps";
import type { Health } from "../../types/incident";
import { ChaosPanel } from "./ChaosPanel";
import { Grave } from "./Grave";
import { type GraveGroup, groupOf } from "./graveLook";
import { IncidentActivity } from "./IncidentActivity";
import { Legend } from "./Legend";
import { BUTTON_PRIMARY } from "./ui";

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
    return `${apps(counts.needsYou)} ${counts.needsYou === 1 ? "needs" : "need"} your attention.`;
  }
  if (counts.atWork > 0) {
    return `Argus is working on ${apps(counts.atWork)}.`;
  }
  if (counts.broken > 0) {
    return `${apps(counts.broken)} ${counts.broken === 1 ? "is" : "are"} unhealthy.`;
  }
  return "No app needs attention.";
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
    { label: "Needs attention", value: counts.needsYou, signal: counts.needsYou > 0 },
    { label: "In progress", value: counts.atWork, signal: false },
    { label: "Unhealthy", value: counts.broken, signal: false },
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

function ClusterStatus({ data, error }: { data: AppsResponse; error: string | null }) {
  const ready = data.apps.reduce((sum, app) => sum + app.readyReplicas, 0);
  const desired = data.apps.reduce((sum, app) => sum + app.replicas, 0);
  const healthy = data.apps.filter((app) =>
    (app.state === "healthy" || app.state === "resolved") && app.replicas > 0 && app.readyReplicas >= app.replicas,
  ).length;
  const title = error ? "Showing last cluster check" : data.problems.length > 0
    ? "Some namespaces could not be checked"
    : "Argus connected";

  return (
    <section aria-labelledby="cluster-status-heading" className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 rounded-2xl border border-border bg-card px-4 py-3">
      <div>
        <h2 id="cluster-status-heading" className="flex items-center gap-2 text-sm font-semibold">
          <Radio aria-hidden="true" className="size-4 text-signal-ink" />
          {title}
        </h2>
        <p className="mt-1 text-xs text-muted-foreground">
          Last cluster check <time dateTime={data.checkedAt}>{formatTime(data.checkedAt)}</time>
        </p>
      </div>
      <p className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-muted-foreground">
        <span><strong className="text-foreground">{healthy} of {data.apps.length}</strong> apps healthy</span>
        <span><strong className="text-foreground">{ready} / {desired}</strong> ready replicas</span>
      </p>
    </section>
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
  const { incidents, error: caseFilesError, loading: activityLoading, openApproval, health } = useIncidents();

  const graves = data?.apps ?? [];
  const counts = useMemo(() => countGroups(graves), [graves]);
  // A waiting approval shows in the tab, like an unread count.
  usePageTitle(counts.needsYou > 0 ? `(${counts.needsYou}) Applications` : "Applications");
  const waiting = graves.filter((app) => app.state === "awaiting_approval" && app.incident);
  const problems = data?.problems ?? [];
  const where = context(health);

  return (
    <div className="flex flex-col gap-8">
      <header className="flex flex-col gap-2">
        <h1 className="font-serif text-4xl tracking-tight italic sm:text-5xl">Applications</h1>
        <p role="status" className="text-lg text-foreground">
          {data === null
            ? loading
              ? "Reading the cluster…"
              : "Applications could not be loaded."
            : verdict(counts, graves.length)}
        </p>
        {where && <p className="text-sm text-faint">{where}</p>}
      </header>

      <div className="grid grid-cols-1 gap-8 lg:grid-cols-[minmax(0,1fr)_16rem]">
        <div className="flex min-w-0 flex-col gap-8">
          <div className="flex flex-col gap-3">
            {data && health?.kubernetesMode === "real" && <ClusterStatus data={data} error={error} />}
            {data && <Summary counts={counts} total={graves.length} />}
          </div>

          {error && (
            <p role="alert" className="rounded-2xl border border-foreground/20 bg-card p-4 text-sm">
              {data === null
                ? `Applications could not be loaded: ${error}. Argus tries again every 10 seconds.`
                : `Could not refresh applications: ${error}. Showing the last available data.`}
            </p>
          )}

          {waiting.length > 0 && <ApprovalStrip waiting={waiting} onReview={openApproval} />}
          {health?.demoMode && health.kubernetesMode === "real" && <ChaosPanel />}
          {problems.length > 0 && <Problems problems={problems} />}
          <IncidentActivity incidents={incidents} error={caseFilesError} loading={activityLoading} />

          {data === null && loading && <Placeholders />}
          {data !== null && graves.length === 0 && problems.length === 0 && (
            <p className="rounded-2xl border border-border bg-card p-6 text-muted-foreground">
              No apps here yet. Deploy one in a watched namespace, or watch another namespace
              with <span className="font-mono text-foreground">WATCHED_NAMESPACES</span>.
            </p>
          )}
          <GraveRows graves={graves} onReview={openApproval} />
        </div>

        <Legend className="lg:sticky lg:top-24 lg:self-start" />
      </div>
    </div>
  );
}
