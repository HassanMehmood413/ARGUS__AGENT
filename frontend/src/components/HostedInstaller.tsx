import { useAuth } from "@clerk/react";
import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";

import { AI_PROVIDERS, checkChoices, DEFAULT_CHOICES, DEFAULT_IMAGE, FILE_NAME, installFile, namespacesOf, newSecrets } from "@/lib/install";
import type { AiChoice, HostedConnection, InstallChoices } from "@/lib/install";
import { CONNECT_SIGN_IN_PATH } from "@/lib/site";

export interface HostedCluster {
  id: string;
  name: string;
  namespaces: string[];
  lastSeenAt: string | null;
}

export interface HostedInstallFile {
  content: string;
  image: string;
}

type Channel = "none" | "telegram" | "slack";
const DRAFT_KEY = "argus.hosted-connect.draft";
const DEFAULT_HOSTED_CHOICES = { ...DEFAULT_CHOICES, image: import.meta.env.VITE_ARGUS_AGENT_IMAGE || DEFAULT_IMAGE };
export const HOSTED_INSTALL_INPUT = "min-h-11 w-full rounded-xl border border-border bg-background px-3 py-2 text-foreground";
const PRIMARY = "inline-flex min-h-11 items-center rounded-xl bg-foreground px-4 py-2 text-sm font-medium text-background disabled:opacity-50";

function readDraft() {
  try {
    return new URLSearchParams(sessionStorage.getItem(DRAFT_KEY) ?? "");
  } catch {
    return new URLSearchParams();
  }
}

function writeDraft(draft: URLSearchParams) {
  try {
    if (draft.size) sessionStorage.setItem(DRAFT_KEY, draft.toString());
    else sessionStorage.removeItem(DRAFT_KEY);
  } catch {
    // The connection can still be completed when the browser disables storage.
  }
}

export function HostedInstallerForm({ onCreated, resumeAfterSignIn = false }: {
  onCreated: (cluster: HostedCluster, file: HostedInstallFile) => void;
  resumeAfterSignIn?: boolean;
}) {
  const { isLoaded, isSignedIn, getToken } = useAuth();
  const navigate = useNavigate();
  const [draft] = useState(() => resumeAfterSignIn ? readDraft() : new URLSearchParams());
  const [name, setName] = useState(draft.get("name") ?? "");
  const [choices, setChoices] = useState<InstallChoices>(() => {
    const ai = draft.get("ai");
    return {
      ...DEFAULT_HOSTED_CHOICES,
      namespaces: draft.get("namespaces") ?? DEFAULT_CHOICES.namespaces,
      liveFixes: draft.get("liveFixes") === "true",
      ai: ai && Object.hasOwn(AI_PROVIDERS, ai) ? ai as AiChoice : "rules",
      image: draft.get("image") ?? DEFAULT_HOSTED_CHOICES.image,
    };
  });
  const [channel, setChannel] = useState<Channel>(() => {
    const value = draft.get("channel");
    return value === "telegram" || value === "slack" ? value : "none";
  });
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState("");

  function set<K extends keyof InstallChoices>(key: K, value: InstallChoices[K]) {
    setChoices((current) => ({ ...current, [key]: value }));
  }

  async function connect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!isLoaded || busy) return;
    if (!isSignedIn) {
      if (resumeAfterSignIn) {
        // Only configuration choices cross the sign-in redirect. Credentials stay in the form.
        writeDraft(new URLSearchParams({
          name, namespaces: choices.namespaces, ai: choices.ai, channel,
          liveFixes: String(choices.liveFixes), image: choices.image,
        }));
      }
      navigate(CONNECT_SIGN_IN_PATH);
      return;
    }

    const safeChoices = {
      ...choices,
      telegramToken: channel === "telegram" ? choices.telegramToken : "",
      telegramChatId: channel === "telegram" ? choices.telegramChatId : "",
      slackWebhookUrl: channel === "slack" ? choices.slackWebhookUrl : "",
    };
    const error = Object.values(checkChoices(safeChoices, true))[0];
    if (error) { setFormError(error); return; }
    setBusy(true);
    setFormError("");
    try {
      const token = await getToken();
      if (!token) throw new Error("Sign in again to connect a cluster.");
      const response = await fetch("/api/v1/clusters", {
        method: "POST", headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
        body: JSON.stringify({ name, namespaces: namespacesOf(safeChoices.namespaces) }),
      });
      const data: HostedConnection & { cluster: HostedCluster; error?: string } = await response.json();
      if (!response.ok) throw new Error(data.error || "Could not create this installation.");
      const file = { content: installFile(safeChoices, newSecrets(), data), image: safeChoices.image };
      if (resumeAfterSignIn) writeDraft(new URLSearchParams());
      onCreated(data.cluster, file);
      setName("");
    } catch (cause) {
      setFormError(cause instanceof Error ? cause.message : "Could not connect this cluster.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={connect} className="grid gap-4 sm:grid-cols-2">
      <label>Cluster name<input className={HOSTED_INSTALL_INPUT} value={name} onChange={(event) => setName(event.target.value)} maxLength={60} required /></label>
      <label>Watched namespaces<input className={HOSTED_INSTALL_INPUT} value={choices.namespaces} onChange={(event) => set("namespaces", event.target.value)} required /></label>
      <label>Diagnosis<select className={HOSTED_INSTALL_INPUT} value={choices.ai} onChange={(event) => set("ai", event.target.value as AiChoice)}>
        <option value="rules">Built-in rules</option>
        {Object.entries(AI_PROVIDERS).map(([id, provider]) => <option key={id} value={id}>{provider.name}</option>)}
      </select></label>
      <label>External alerts<select className={HOSTED_INSTALL_INPUT} value={channel} onChange={(event) => setChannel(event.target.value as Channel)}>
        <option value="none">No external alerts</option><option value="telegram">Telegram</option><option value="slack">Slack</option>
      </select></label>
      {isSignedIn && <>
        {choices.ai !== "rules" && <label>Provider API key<input type="password" className={HOSTED_INSTALL_INPUT} value={choices.apiKey} onChange={(event) => set("apiKey", event.target.value)} required /></label>}
        {channel === "telegram" && <><label>Telegram bot token<input type="password" className={HOSTED_INSTALL_INPUT} value={choices.telegramToken} onChange={(event) => set("telegramToken", event.target.value)} required /></label><label>Telegram chat ID<input className={HOSTED_INSTALL_INPUT} value={choices.telegramChatId} onChange={(event) => set("telegramChatId", event.target.value)} required /></label></>}
        {channel === "slack" && <label>Slack incoming webhook<input type="password" className={HOSTED_INSTALL_INPUT} value={choices.slackWebhookUrl} onChange={(event) => set("slackWebhookUrl", event.target.value)} required /></label>}
      </>}
      <label className="sm:col-span-2"><input className="mr-2" type="checkbox" checked={choices.liveFixes} onChange={(event) => set("liveFixes", event.target.checked)} />Apply live fixes</label>
      <details className="sm:col-span-2"><summary className="cursor-pointer text-sm">Advanced</summary><label>Container image<input className={HOSTED_INSTALL_INPUT} value={choices.image} onChange={(event) => set("image", event.target.value)} required /></label></details>
      {formError && <p role="alert" className="sm:col-span-2 text-signal-ink">{formError}</p>}
      <button className={`${PRIMARY} justify-self-start sm:col-span-2`} disabled={!isLoaded || busy} type="submit" formNoValidate={!isSignedIn}>
        {busy ? "Preparing install file…" : isSignedIn ? "Create install file" : "Sign in to download"}
      </button>
    </form>
  );
}

export function HostedInstallDownload({ file }: { file: HostedInstallFile }) {
  const { isLoaded, isSignedIn } = useAuth();
  if (!isLoaded || !isSignedIn) return null;

  function download() {
    const url = URL.createObjectURL(new Blob([file.content], { type: "application/yaml" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = FILE_NAME;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  return (
    <div className="grid min-w-0 gap-3 rounded-xl border border-border p-4">
      <button type="button" className={`${PRIMARY} justify-self-start`} onClick={download}>Download {FILE_NAME}</button>
      {file.image === DEFAULT_IMAGE && <p className="text-sm text-muted-foreground">Build the image from the source repository and load it into kind. For another cluster, choose an image it can pull under Advanced.</p>}
      <pre className="overflow-x-auto rounded-lg bg-background p-3 text-sm">{file.image === DEFAULT_IMAGE ? `docker build -t ${DEFAULT_IMAGE} .\nkind load docker-image ${DEFAULT_IMAGE} --name YOUR_CLUSTER\n` : ""}{`kubectl config get-contexts\nkubectl --context YOUR_CONTEXT apply -f ${FILE_NAME}\nkubectl --context YOUR_CONTEXT -n argus rollout status deployment/argus`}</pre>
      <p className="text-sm text-muted-foreground">Replace the placeholders with your cluster name and context. Keep the file private. Cluster status updates in your dashboard.</p>
    </div>
  );
}
