import { CircleHelp } from "lucide-react";
import type { ReactNode } from "react";

import {
  formatMemoryUse,
  formatMillicores,
  formatRestartRate,
  podStatus,
} from "../../lib/format";
import { cn } from "../../lib/utils";
import type { Incident } from "../../types/incident";
import { GRAVE_LOOK, TONE_ICON } from "./graveLook";

function Facts({ children }: { children: ReactNode }) {
  return (
    <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-sm">{children}</dl>
  );
}

function Fact({ name, children }: { name: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-muted-foreground">{name}</dt>
      <dd className="break-words">{children}</dd>
    </>
  );
}

function Part({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <h3 className="text-sm font-semibold">{title}</h3>
      {children}
    </div>
  );
}

/** What Argus looked at (spec R2.3): the pod, the Deployment, metrics, logs, events. */
export function EvidencePanel({ incident }: { incident: Incident }) {
  const evidence = incident.evidence;
  if (!evidence) {
    return <p className="text-sm text-muted-foreground">No evidence has been collected yet.</p>;
  }
  const pod = podStatus(incident);
  const look = pod.state ? GRAVE_LOOK[pod.state] : null;
  const Icon = look?.icon ?? CircleHelp;

  return (
    <div className="flex flex-col gap-6">
      <p className="flex items-center gap-2.5 text-sm">
        <span
          className={cn(
            "grid size-8 shrink-0 place-items-center rounded-full",
            TONE_ICON[look?.tone ?? "calm"],
          )}
        >
          <Icon aria-hidden="true" className="size-4" strokeWidth={1.75} />
        </span>
        <span>Pod state: {pod.label}</span>
      </p>

      <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
        {evidence.pod && (
          <Part title="Pod">
            <Facts>
              <Fact name="Pod">
                <span className="font-mono text-[0.85rem]">{evidence.pod.name}</span>
              </Fact>
              <Fact name="Container">{evidence.pod.container || "unknown"}</Fact>
              <Fact name="Image">{evidence.pod.image}</Fact>
              <Fact name="Restarts">{evidence.pod.restartCount}</Fact>
              <Fact name="Last termination">
                {evidence.pod.lastTerminationReason ?? "none"}
                {typeof evidence.pod.lastExitCode === "number" &&
                  ` (exit code ${evidence.pod.lastExitCode})`}
              </Fact>
              <Fact name="Node">{evidence.pod.node || "unknown"}</Fact>
            </Facts>
          </Part>
        )}

        {evidence.deployment && (
          <Part title="Deployment">
            <Facts>
              <Fact name="Name">{evidence.deployment.name}</Fact>
              <Fact name="Ready">
                {evidence.deployment.readyReplicas} of {evidence.deployment.replicas} replicas
              </Fact>
              <Fact name="Memory limit">
                {evidence.deployment.containers
                  .map((container) => `${container.name}: ${container.memoryLimit ?? "none"}`)
                  .join(", ") || "none"}
              </Fact>
            </Facts>
            {evidence.deployment.revisions.length > 0 && (
              <ul className="flex flex-col gap-1 text-sm" aria-label="Revision history">
                {evidence.deployment.revisions.map((revision) => (
                  <li key={revision.replicaSet} className="text-muted-foreground">
                    Revision {revision.revision}
                    {revision.revision === evidence.deployment?.revision && " (current)"}:{" "}
                    {revision.images.join(", ") || "unknown image"}, {revision.readyReplicas} of{" "}
                    {revision.replicas} ready
                  </li>
                ))}
              </ul>
            )}
          </Part>
        )}

        {evidence.metrics && (
          <Part title="Metrics">
            <Facts>
              <Fact name="Memory">
                {formatMemoryUse(
                  evidence.metrics.memoryUsageBytes,
                  evidence.metrics.memoryLimitBytes,
                )}
              </Fact>
              <Fact name="CPU">{formatMillicores(evidence.metrics.cpuUsageMillicores)}</Fact>
              <Fact name="Restarts">
                {formatRestartRate(evidence.metrics.restartRatePerMinute)}
              </Fact>
            </Facts>
          </Part>
        )}

        <Part title="Kubernetes events">
          {evidence.events.length === 0 ? (
            <p className="text-sm text-muted-foreground">No events.</p>
          ) : (
            <ul className="flex flex-col gap-1.5 text-sm">
              {evidence.events.map((event) => (
                <li key={`${event.reason}-${event.message}`} className="break-words">
                  <span className="font-medium">
                    {event.type}: {event.reason}
                  </span>{" "}
                  <span className="text-muted-foreground">
                    ×{event.count}: {event.message}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Part>
      </div>

      {evidence.warnings.length > 0 && (
        <ul className="flex flex-col gap-1 text-sm text-muted-foreground">
          {evidence.warnings.map((warning) => (
            <li key={warning}>Note: {warning}</li>
          ))}
        </ul>
      )}

      <Part
        title={`Log tail${evidence.logSource === "previous" ? " (from the container run that crashed)" : ""}`}
      >
        <pre className="max-h-80 overflow-auto rounded-xl border border-border bg-background p-3 font-mono text-xs leading-relaxed wrap-normal whitespace-pre-wrap text-muted-foreground">
          {evidence.logs || "(no log output)"}
        </pre>
      </Part>
    </div>
  );
}
