import {
  Bell,
  Boxes,
  Check,
  CircleCheck,
  Copy,
  Gauge,
  Radio,
  RefreshCw,
  Stethoscope,
  TriangleAlert,
} from "lucide-react";
import { type ReactNode, useEffect, useRef, useState } from "react";

import { getComponents } from "../../api/client";
import { formatClock } from "../../lib/format";
import { usePageTitle } from "../../lib/usePageTitle";
import { cn } from "../../lib/utils";
import { useIncidents } from "../../state/IncidentsProvider";
import { useLiveResource } from "../../state/useLiveResource";
import type { Health } from "../../types/incident";
import type { Components } from "../../types/status";
import { SummonControl } from "../SummonControl";
import { BUTTON_QUIET } from "./ui";

/** The checks are cached 10 s on the server; asking every 15 s keeps the page honest. */
export const COMPONENTS_POLL_MS = 15_000;

/** An answer in words, with its icon: never colour alone. */
function Verdict({ ok, children }: { ok: boolean; children?: ReactNode }) {
  const Icon = ok ? CircleCheck : TriangleAlert;
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 text-sm font-medium",
        ok ? "text-foreground" : "text-signal-ink",
      )}
    >
      <Icon aria-hidden="true" className={cn("size-4 shrink-0", ok ? "text-muted-foreground" : "")} />
      {children ?? (ok ? "Connected" : "Needs attention")}
    </span>
  );
}

function CheckCard({
  title,
  icon,
  ok,
  verdict,
  children,
}: {
  title: string;
  icon: ReactNode;
  ok: boolean;
  verdict?: string;
  children: ReactNode;
}) {
  return (
    <li
      className={cn(
        "flex flex-col gap-3 rounded-2xl border bg-card p-5",
        ok ? "border-border" : "border-signal/60",
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="flex items-center gap-2 font-semibold">
          {icon}
          {title}
        </h3>
        <Verdict ok={ok}>{verdict}</Verdict>
      </div>
      <div className="flex flex-col gap-2 text-sm text-muted-foreground">{children}</div>
    </li>
  );
}

function Channel({ name, on, detail }: { name: string; on: boolean; detail?: string }) {
  return (
    <li className="flex items-center justify-between gap-3">
      <span className="text-foreground">{name}</span>
      <span className="text-right">
        {on ? "Set up" : "Not set up"}
        {detail && on && <span className="block text-xs text-faint">{detail}</span>}
      </span>
    </li>
  );
}

function Mode({ health }: { health: Health | null }) {
  if (health === null) {
    return null;
  }
  return (
    <section
      aria-labelledby="mode-heading"
      className="flex flex-col gap-2 rounded-2xl border border-border bg-paper p-5"
    >
      <h2 id="mode-heading" className="text-sm font-semibold">
        How Argus runs
      </h2>
      <ul className="flex flex-col gap-1.5 text-sm text-muted-foreground">
        <li>
          <span className="font-medium text-foreground">
            {health.dryRun ? "Dry run" : "Live"}:
          </span>{" "}
          {health.dryRun
            ? "Argus says what it would do and changes nothing in the cluster."
            : "approved fixes are applied to the cluster."}
        </li>
        {health.demoMode && (
          <li>
            <span className="font-medium text-foreground">Demo:</span> anyone with the access
            code can approve fixes and break the demo apps.
          </li>
        )}
        <li>
          <span className="font-medium text-foreground">Acting alone:</span> only a low-risk
          fix, and only above {Math.round(health.confidenceThreshold * 100)}% confidence. A
          medium or high-risk fix always waits for a person.
        </li>
        <li>
          <span className="font-medium text-foreground">Version:</span> {health.version}
        </li>
      </ul>
    </section>
  );
}

/** A file or configuration to copy, with its heading and what to do with it. */
function Snippet({
  id,
  title,
  intro,
  text,
}: {
  id: string;
  title: string;
  intro: ReactNode;
  text: string;
}) {
  const [copied, setCopied] = useState(false);
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => setCopied(false), 2000);
    } catch {
      // No clipboard (an old browser, or no permission): the text can be selected.
    }
  }

  return (
    <section aria-labelledby={id} className="flex flex-col gap-3">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 id={id} className="text-lg font-semibold">
            {title}
          </h2>
          <p className="mt-1 text-sm text-muted-foreground">{intro}</p>
        </div>
        <button type="button" onClick={() => void copy()} className={BUTTON_QUIET}>
          {copied ? (
            <Check aria-hidden="true" className="size-4" />
          ) : (
            <Copy aria-hidden="true" className="size-4" />
          )}
          {copied ? "Copied" : "Copy"}
          <span className="sr-only">: {title}</span>
        </button>
      </div>
      <pre className="overflow-x-auto rounded-2xl border border-border bg-background p-4 font-mono text-xs leading-relaxed wrap-normal text-muted-foreground">
        {text}
      </pre>
      <p role="status" className="sr-only">
        {copied ? `Copied: ${title}.` : ""}
      </p>
    </section>
  );
}

function Checks({ components }: { components: Components }) {
  const { kubernetes, prometheus, llm, notifications } = components;
  return (
    <ul className="grid grid-cols-1 gap-4 md:grid-cols-2">
      <CheckCard
        title="Kubernetes"
        icon={<Boxes aria-hidden="true" className="size-4 text-muted-foreground" />}
        ok={kubernetes.ok}
      >
        <p>
          {kubernetes.mode === "real"
            ? "Reads the cluster Argus has credentials for."
            : "Built-in demo apps: no cluster is read."}
        </p>
        <ul className="flex flex-col gap-2">
          {kubernetes.namespaces.map((check) => (
            <li key={check.namespace} className="flex flex-col gap-0.5">
              <span className="flex flex-wrap items-center gap-2">
                <Verdict ok={check.ok}>
                  <span className="font-mono">{check.namespace}</span>
                </Verdict>
                <span>{check.message}</span>
              </span>
              {check.apps.length > 0 && (
                <span className="pl-6 text-xs text-faint">{check.apps.join(", ")}</span>
              )}
            </li>
          ))}
          {kubernetes.namespaces.length === 0 && (
            <li>No namespace is watched: set WATCHED_NAMESPACES.</li>
          )}
        </ul>
      </CheckCard>

      <CheckCard
        title="Prometheus"
        icon={<Gauge aria-hidden="true" className="size-4 text-muted-foreground" />}
        ok={prometheus.ok}
      >
        <p>{prometheus.message}</p>
        {prometheus.address && <p className="font-mono text-xs">{prometheus.address}</p>}
        <p className="text-xs text-faint">
          Metrics are extra evidence: without them Argus still works from Kubernetes alone.
        </p>
      </CheckCard>

      <CheckCard
        title="Diagnosis"
        icon={<Stethoscope aria-hidden="true" className="size-4 text-muted-foreground" />}
        ok={llm.ok}
        verdict={llm.ok ? "Ready" : "Needs attention"}
      >
        <p className="text-foreground">{llm.model ?? "The built-in rules"}</p>
        <p>{llm.message}</p>
        <p className="text-xs text-faint">Checking never calls the model: a call costs money.</p>
      </CheckCard>

      <CheckCard
        title="Notifications"
        icon={<Bell aria-hidden="true" className="size-4 text-muted-foreground" />}
        ok
        verdict={
          notifications.slack || notifications.webhook || notifications.telegram
            ? "Set up"
            : "None yet"
        }
      >
        <ul className="flex flex-col gap-1.5">
          <Channel
            name="Telegram"
            on={notifications.telegram}
            detail={
              notifications.telegramApprovals
                ? "Approve and Reject work from the chat"
                : "Messages only: decide in the case file"
            }
          />
          <Channel name="Slack" on={notifications.slack} />
          <Channel name="Webhook" on={notifications.webhook} />
        </ul>
      </CheckCard>
    </ul>
  );
}

/**
 * The Summoning Circle (spec phase-5-haunted-ui R3): is Argus connected to
 * everything it needs? The checks in words, how Argus runs, the Alertmanager
 * configuration to copy, and "Test Argus".
 */
export function SummoningCircle() {
  usePageTitle("The Summoning Circle");
  const { health, refresh } = useIncidents();
  const { data, error, loading, reload } = useLiveResource(getComponents, COMPONENTS_POLL_MS);

  return (
    <div className="flex flex-col gap-8">
      <header className="flex flex-col gap-2">
        <h1 className="font-serif text-4xl tracking-tight italic sm:text-5xl">
          The Summoning Circle
        </h1>
        <p className="text-lg">Is Argus connected to everything it needs?</p>
      </header>

      {error && (
        <p role="alert" className="rounded-2xl border border-foreground/20 bg-card p-4 text-sm">
          The checks could not be read: {error}.
        </p>
      )}

      <section aria-labelledby="checks-heading" className="flex flex-col gap-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 id="checks-heading" className="text-lg font-semibold">
            Connections
          </h2>
          <div className="flex items-center gap-3 text-sm text-faint">
            {data && (
              <span>
                Checked at{" "}
                <time dateTime={data.checkedAt} className="tabular-nums">
                  {formatClock(data.checkedAt)}
                </time>
              </span>
            )}
            <button type="button" onClick={reload} className={BUTTON_QUIET}>
              <RefreshCw aria-hidden="true" className="size-4" />
              Check again
            </button>
          </div>
        </div>
        {data ? (
          <Checks components={data} />
        ) : (
          loading && (
            <p role="status" className="text-muted-foreground">
              Checking the connections…
            </p>
          )
        )}
      </section>

      <Mode health={health} />

      {data && (
        <>
          <Snippet
            id="rules-heading"
            title="1. Tell Prometheus when to call Argus"
            intro={
              <>
                The alert rules for the namespaces Argus watches. Save them as{" "}
                <span className="font-mono text-foreground">argus-alert-rules.yaml</span> and
                run <span className="font-mono text-foreground">kubectl apply -f argus-alert-rules.yaml</span>.
              </>
            }
            text={data.alertRules}
          />
          <Snippet
            id="snippet-heading"
            title="2. Send the alerts to Argus"
            intro={
              <>
                Add this to your Alertmanager configuration, its route first. Alertmanager must
                reach the address in it: inside the cluster that is Argus&apos;s Service
                (ALERTMANAGER_BASE_URL); from a local kind cluster to this machine,{" "}
                <span className="font-mono text-foreground">http://host.docker.internal:8000</span>.
              </>
            }
            text={data.alertmanagerSnippet}
          />
        </>
      )}

      <section aria-labelledby="test-heading" className="flex flex-col gap-3">
        <h2 id="test-heading" className="flex items-center gap-2 text-lg font-semibold">
          <Radio aria-hidden="true" className="size-4 text-muted-foreground" />
          Test Argus
        </h2>
        <SummonControl onSummoned={() => void refresh()} />
      </section>
    </div>
  );
}
