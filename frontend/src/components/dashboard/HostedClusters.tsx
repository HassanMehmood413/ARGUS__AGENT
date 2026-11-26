import { useAuth } from "@clerk/react";
import { useEffect, useState, type FormEvent } from "react";

import { actionLabel, formatTime, STATUS_LABEL } from "@/lib/format";
import { AI_PROVIDERS, checkChoices, DEFAULT_CHOICES, DEFAULT_IMAGE, FILE_NAME, installFile, namespacesOf, newSecrets } from "@/lib/install";
import type { IncidentStatus } from "@/types/incident";
import type { InstallChoices, HostedConnection } from "@/lib/install";
import { BUTTON_PRIMARY, BUTTON_QUIET } from "./ui";

interface Cluster {
  id: string;
  name: string;
  namespaces: string[];
  lastSeenAt: string | null;
}

interface Snapshot {
  dryRun: boolean;
  apps: { name: string; namespace: string; state: string; detail: string; replicas: number; readyReplicas: number }[];
  incidents: { id: string; name: string; namespace: string; status: IncidentStatus; createdAt: string; updatedAt: string;
    decision: string | null; decisionSource: string | null; verified: boolean; cause: string | null;
    action: string | null; report: string | null }[];
  problems: { namespace: string; message: string }[];
}

const INPUT = "min-h-11 w-full rounded-xl border border-border bg-background px-3 py-2 text-foreground";

function download(content: string) {
  const url = URL.createObjectURL(new Blob([content], { type: "application/yaml" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = FILE_NAME;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function ClusterActivity({ incidents }: { incidents: Snapshot["incidents"] }) {
  const intervalMs = 4 * 60 * 60 * 1000;
  const start = Date.now() - 6 * intervalMs;
  const periods = Array.from({ length: 6 }, (_, index) => ({
    start: start + index * intervalMs, opened: 0, verified: 0,
  }));
  for (const incident of incidents) {
    const opened = periods[Math.floor((Date.parse(incident.createdAt) - start) / intervalMs)];
    const verified = periods[Math.floor((Date.parse(incident.updatedAt) - start) / intervalMs)];
    if (opened) opened.opened += 1;
    if (verified && incident.verified && incident.status === "resolved") verified.verified += 1;
  }
  const max = Math.max(1, ...periods.flatMap((period) => [period.opened, period.verified]));
  return <figure className="grid gap-2 rounded-xl border border-border p-3 text-sm">
    <figcaption className="font-semibold">Recent activity · last 24 hours</figcaption>
    <p className="text-muted-foreground">Orange shows incidents opened, light bars show verified fixes.</p>
    <ol aria-label="Activity by four-hour interval" className="grid grid-cols-6 gap-2">
      {periods.map((period) => {
        const label = `${formatTime(new Date(period.start).toISOString())}, ${period.opened} opened, ${period.verified} verified`;
        return <li key={period.start} title={label} className="flex h-16 items-end justify-center gap-1 rounded bg-background px-1">
          <span className="sr-only">{label}</span>
          <span aria-hidden="true" className="max-w-5 flex-1 rounded-t bg-signal" style={{ height: `${100 * period.opened / max}%` }} />
          <span aria-hidden="true" className="max-w-5 flex-1 rounded-t bg-foreground/70" style={{ height: `${100 * period.verified / max}%` }} />
        </li>;
      })}
    </ol>
  </figure>;
}

function ClusterOverview({ cluster, snapshot }: { cluster: Cluster; snapshot: Snapshot | null }) {
  if (!snapshot) return <p className="text-muted-foreground">Apply the install file and wait for Argus to check in.</p>;
  const healthy = snapshot.apps.filter((app) => app.state === "healthy" || app.state === "resolved").length;
  const waiting = snapshot.incidents.filter((issue) => issue.status === "awaiting_approval").length;
  const verified = snapshot.incidents.filter((issue) => issue.verified && issue.status === "resolved").length;
  const lastSeen = cluster.lastSeenAt;
  const connected = lastSeen !== null && Date.now() - Date.parse(lastSeen) < 75_000;
  return (
    <section className="grid gap-5">
      <div className="flex flex-wrap items-center gap-3 text-sm text-muted-foreground">
        <strong className="text-foreground">{connected ? "Argus connected" : "Cluster offline"}</strong>
        {lastSeen && <span>Last check-in {formatTime(lastSeen)}</span>}
        <span>{snapshot.dryRun ? "Dry run" : "Live fixes"}</span>
      </div>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {[["Apps watched", snapshot.apps.length], ["Healthy apps", healthy], ["Waiting for approval", waiting], ["Verified fixes", verified]].map(([label, value]) => (
          <div key={label} className="grid gap-1 rounded-xl border border-border bg-background p-3 text-sm">
            <strong className="text-2xl">{value}</strong><span className="text-muted-foreground">{label}</span>
          </div>
        ))}
      </div>
      <ClusterActivity incidents={snapshot.incidents} />
      {snapshot.problems.map((problem) => (
        <p key={problem.namespace} role="status" className="text-sm text-signal-ink">{problem.namespace} · {problem.message}</p>
      ))}
      <div className="grid gap-2">
        <h3 className="font-semibold">Applications</h3>
        {snapshot.apps.map((app) => (
          <div key={`${app.namespace}/${app.name}`} className="grid gap-1 rounded-xl border border-border p-3 text-sm">
            <strong className="wrap-anywhere">{app.name} <span className="font-normal text-muted-foreground">{app.namespace}</span></strong>
            <span className="text-muted-foreground">{app.readyReplicas} / {app.replicas} ready · {app.detail}</span>
          </div>
        ))}
        {snapshot.apps.length === 0 && <p className="text-sm text-muted-foreground">No applications reported yet.</p>}
      </div>
      <div className="grid gap-2">
        <h3 className="font-semibold">Recent incidents</h3>
        {snapshot.incidents.map((issue) => (
          <details key={issue.id} className="rounded-xl border border-border p-3 text-sm">
            <summary className="cursor-pointer wrap-anywhere">
              <strong>{issue.name}</strong> · {issue.verified && issue.status === "resolved" ? "Fix verified" : STATUS_LABEL[issue.status] ?? issue.status}
              <span className="ml-2 text-muted-foreground">{issue.namespace} · {formatTime(issue.updatedAt)}</span>
            </summary>
            {issue.decision && <p className="mt-2">{issue.decision === "approved" ? "Approved" : "Rejected"}{issue.decisionSource ? ` via ${issue.decisionSource}` : ""}</p>}
            {issue.cause && <p className="mt-2">{issue.cause}</p>}
            {issue.action && <p className="mt-2">Proposed fix · {actionLabel(issue.action)}</p>}
            {issue.report && <p className="mt-2 whitespace-pre-wrap text-muted-foreground">{issue.report}</p>}
          </details>
        ))}
        {snapshot.incidents.length === 0 && <p className="text-sm text-muted-foreground">No incidents reported yet.</p>}
      </div>
    </section>
  );
}

export default function HostedClusters() {
  const { getToken } = useAuth();
  const [clusters, setClusters] = useState<Cluster[]>([]);
  const [activeId, setActiveId] = useState("");
  const [detail, setDetail] = useState<(Cluster & { snapshot: Snapshot | null }) | null>(null);
  const [name, setName] = useState("");
  const [choices, setChoices] = useState({ ...DEFAULT_CHOICES, image: import.meta.env.VITE_ARGUS_AGENT_IMAGE || DEFAULT_IMAGE });
  const [channel, setChannel] = useState("none");
  const [file, setFile] = useState<{ content: string; image: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState("");
  const [loadError, setLoadError] = useState("");
  const id = activeId || clusters[0]?.id;

  useEffect(() => {
    const controller = new AbortController();
    async function refresh() {
      const token = await getToken();
      if (!token || controller.signal.aborted) return;
      const headers = { Authorization: `Bearer ${token}` };
      const response = await fetch("/api/v1/clusters", { headers, signal: controller.signal });
      if (!response.ok) throw new Error("Could not load clusters.");
      const data: { clusters?: Cluster[] } = await response.json();
      if (controller.signal.aborted || !Array.isArray(data.clusters)) return;
      setClusters(data.clusters);
      if (!id || !data.clusters.some((cluster) => cluster.id === id)) {
        if (id) setActiveId("");
        setDetail(null);
      } else {
        const result = await fetch(`/api/v1/clusters?id=${id}`, { headers, signal: controller.signal });
        if (!result.ok) throw new Error("Could not load the selected cluster.");
        const payload = await result.json();
        if (!controller.signal.aborted) setDetail(payload.cluster);
      }
      if (!controller.signal.aborted) setLoadError("");
    }
    const update = () => void refresh().catch(() => {
      if (!controller.signal.aborted) setLoadError("Could not refresh cluster data.");
    });
    update();
    const interval = window.setInterval(update, 15_000);
    return () => { controller.abort(); window.clearInterval(interval); };
  }, [getToken, id]);

  function set<K extends keyof InstallChoices>(key: K, value: InstallChoices[K]) {
    setChoices((current) => ({ ...current, [key]: value }));
  }

  async function connect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const safeChoices = { ...choices,
      telegramToken: channel === "telegram" ? choices.telegramToken : "",
      telegramChatId: channel === "telegram" ? choices.telegramChatId : "",
      slackWebhookUrl: channel === "slack" ? choices.slackWebhookUrl : "",
    };
    const error = Object.values(checkChoices(safeChoices, true))[0];
    if (error) { setFormError(error); return; }
    setBusy(true); setFormError("");
    try {
      const token = await getToken();
      if (!token) throw new Error("Sign in again to connect a cluster.");
      const response = await fetch("/api/v1/clusters", {
        method: "POST", headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
        body: JSON.stringify({ name, namespaces: namespacesOf(safeChoices.namespaces) }),
      });
      const data: HostedConnection & { cluster: Cluster; error?: string } = await response.json();
      if (!response.ok) throw new Error(data.error || "Could not create this installation.");
      setFile({ content: installFile(safeChoices, newSecrets(), data), image: choices.image });
      setClusters((current) => [...current, data.cluster]);
      setActiveId(data.cluster.id);
      setName("");
    } catch (cause) {
      setFormError(cause instanceof Error ? cause.message : "Could not connect this cluster.");
    } finally { setBusy(false); }
  }

  async function disconnect(cluster: Cluster) {
    if (!window.confirm(`Disconnect ${cluster.name} and delete its hosted data?`)) return;
    try {
      const token = await getToken();
      const response = await fetch(`/api/v1/clusters?id=${cluster.id}`, { method: "DELETE", headers: { Authorization: `Bearer ${token}` } });
      if (!response.ok) throw new Error("Could not disconnect this cluster.");
      setClusters((current) => current.filter((item) => item.id !== cluster.id));
      setActiveId(""); setDetail(null); setFile(null);
    } catch { setLoadError("Could not disconnect this cluster."); }
  }

  return (
    <section className="grid gap-5 rounded-2xl border border-border bg-card p-4 sm:p-6">
      <h2 className="text-xl font-semibold">Clusters</h2>
      {loadError && <p role="alert" className="text-signal-ink">{loadError}</p>}
      {clusters.length === 0 && <p className="text-muted-foreground">No clusters connected.</p>}
      {clusters.length > 0 && <label>Cluster<select value={id} onChange={(event) => setActiveId(event.target.value)} className={INPUT}>
        {clusters.map((cluster) => <option key={cluster.id} value={cluster.id}>{cluster.name}</option>)}
      </select></label>}
      {detail && detail.id === id && <>
        <ClusterOverview cluster={detail} snapshot={detail.snapshot} />
        <button type="button" className={`${BUTTON_QUIET} justify-self-start`} onClick={() => void disconnect(detail)}>Disconnect cluster</button>
      </>}
      <details open={clusters.length === 0 && file === null ? true : undefined} className="rounded-xl border border-border p-4">
        <summary className="cursor-pointer font-semibold">Connect a cluster</summary>
        <form onSubmit={connect} className="mt-4 grid gap-4 sm:grid-cols-2">
          <label>Cluster name<input className={INPUT} value={name} onChange={(event) => setName(event.target.value)} maxLength={60} required /></label>
          <label>Watched namespaces<input className={INPUT} value={choices.namespaces} onChange={(event) => set("namespaces", event.target.value)} required /></label>
          <label>Diagnosis<select className={INPUT} value={choices.ai} onChange={(event) => set("ai", event.target.value as InstallChoices["ai"])}>
            <option value="rules">Built-in rules</option>
            {Object.keys(AI_PROVIDERS).map((provider) => <option key={provider} value={provider}>{AI_PROVIDERS[provider as keyof typeof AI_PROVIDERS].name}</option>)}
          </select></label>
          <label>External alerts<select className={INPUT} value={channel} onChange={(event) => setChannel(event.target.value)}>
            <option value="none">No external alerts</option><option value="telegram">Telegram</option><option value="slack">Slack</option>
          </select></label>
          {choices.ai !== "rules" && <label>Provider API key<input type="password" className={INPUT} value={choices.apiKey} onChange={(event) => set("apiKey", event.target.value)} required /></label>}
          {channel === "telegram" && <><label>Telegram bot token<input type="password" className={INPUT} value={choices.telegramToken} onChange={(event) => set("telegramToken", event.target.value)} required /></label><label>Telegram chat ID<input className={INPUT} value={choices.telegramChatId} onChange={(event) => set("telegramChatId", event.target.value)} required /></label></>}
          {channel === "slack" && <label>Slack incoming webhook<input type="password" className={INPUT} value={choices.slackWebhookUrl} onChange={(event) => set("slackWebhookUrl", event.target.value)} required /></label>}
          <label className="sm:col-span-2"><input className="mr-2" type="checkbox" checked={choices.liveFixes} onChange={(event) => set("liveFixes", event.target.checked)} />Apply live fixes</label>
          <details className="sm:col-span-2"><summary className="cursor-pointer text-sm">Advanced</summary><label>Container image<input className={INPUT} value={choices.image} onChange={(event) => set("image", event.target.value)} required /></label></details>
          {formError && <p role="alert" className="sm:col-span-2 text-signal-ink">{formError}</p>}
          <button className={`${BUTTON_PRIMARY} justify-self-start sm:col-span-2`} disabled={busy} type="submit">{busy ? "Preparing install file…" : "Create install file"}</button>
        </form>
      </details>
      {file && <div className="grid gap-3 rounded-xl border border-border p-4">
        <button type="button" className={`${BUTTON_PRIMARY} justify-self-start`} onClick={() => download(file.content)}>Download {FILE_NAME}</button>
        {file.image === DEFAULT_IMAGE && <p className="text-sm text-muted-foreground">Build the image from the source repository and load it into kind. For another cluster, choose an image it can pull under Advanced.</p>}
        <pre className="overflow-x-auto rounded-lg bg-background p-3 text-sm">{file.image === DEFAULT_IMAGE ? `docker build -t ${DEFAULT_IMAGE} .\nkind load docker-image ${DEFAULT_IMAGE} --name YOUR_CLUSTER\n` : ""}{`kubectl config get-contexts\nkubectl --context YOUR_CONTEXT apply -f ${FILE_NAME}\nkubectl --context YOUR_CONTEXT -n argus rollout status deployment/argus`}</pre>
        <p className="text-sm text-muted-foreground">Replace the placeholders with your cluster name and context. Keep the file private. Cluster status updates here automatically.</p>
      </div>}
    </section>
  );
}
