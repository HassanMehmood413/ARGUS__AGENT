/**
 * Every word and number of the landing page (spec phase-5-landing, design "Data
 * Models"), in one place so each can be checked against the code and the exit check.
 *
 * - The Telegram messages are the ones Argus sent in the Phase 4 exit check on the
 *   kind cluster, word for word except the approver's name and some shortening.
 * - The terminal lines follow the backend's log of memory-zombie's incident.
 * - "With Argus" uses the durations measured in that run: the request a few seconds
 *   after the alert, the approval 3 s after the request, healthy 25 s after the fix.
 * - "Without Argus" is a typical night of doing the same by hand, and says so.
 */

export const PITCH = {
  problem: "Your cluster breaks at 3 AM.",
  promise: "Argus fixes it — and only wakes you when it matters.",
  summary:
    "Argus is an AI on-call agent for Kubernetes. When an app breaks, it reads the " +
    "evidence, finds the root cause, fixes what is safe by itself, asks you in Telegram " +
    "before anything risky — and checks that every fix really worked.",
  badge: "Kiroween 2026 · AI on-call for Kubernetes",
};

/** The failures Argus recognises, as Kubernetes names them. */
export const FAILURES = ["OOMKilled", "ImagePullBackOff", "CrashLoopBackOff", "a hung process"];

export interface TimelineStep {
  time: string;
  text: string;
  /** A command typed by hand, shown as code. */
  command?: string;
}

/** A typical night without Argus: the same incident, fixed by hand. */
export const WITHOUT_ARGUS: TimelineStep[] = [
  { time: "03:07", text: "Your phone buzzes. memory-zombie is down." },
  { time: "03:12", text: "Laptop, VPN, and the first command.", command: "kubectl get pods -n crypt" },
  { time: "03:19", text: "CrashLoopBackOff. Logs say nothing.", command: "kubectl logs --previous" },
  { time: "03:24", text: "There it is: OOMKilled, 64Mi limit.", command: "kubectl describe pod" },
  { time: "03:33", text: "Find the Deployment, raise the limit.", command: "kubectl edit deploy" },
  { time: "03:46", text: "Watch the rollout. Is it staying up? Back to bed, wide awake." },
];

/** The same incident with Argus, with the durations of the exit check. */
export const WITH_ARGUS: TimelineStep[] = [
  { time: "03:07:00", text: "Alertmanager fires: memory-zombie OOMKilled." },
  { time: "03:07:05", text: "Root cause found: the 64Mi limit. Argus asks you in Telegram." },
  { time: "03:07:08", text: "You tap Approve, half asleep." },
  { time: "03:07:34", text: "Healthy and stable. Argus says so in the same thread." },
];

/** The small fix Argus made that same night without waking anyone (a restart, low risk). */
export const ALSO_TONIGHT = {
  time: "02:51",
  text: "frozen-specter stopped answering. Argus restarted it by itself and checked it was healthy 25 s later. Its message waits for you in the morning.",
};

export const TOTALS = {
  without: { value: 39, unit: "minutes awake", note: "a typical night, by hand" },
  with: { value: 34, unit: "seconds, one tap", note: "measured on a real cluster, with a 3-second tap" },
};

export type ChatTone = "fixed" | "ask" | "approved" | "human";

export interface ChatMessage {
  id: string;
  tone: ChatTone;
  headline: string;
  lines: { label?: string; text: string }[];
  buttons?: boolean;
  /** A reply in the thread of an earlier message. */
  reply?: boolean;
}

/** Argus's messages in Telegram, from the exit check. */
export const CHAT: ChatMessage[] = [
  {
    id: "specter-fixed",
    tone: "fixed",
    headline: "✅ frozen-specter in crypt is healthy again",
    lines: [
      { label: "What happened", text: "The app stopped answering its readiness probe." },
      { label: "What I did", text: "I restarted frozen-specter (a rolling restart)." },
      { text: "It is low risk and my confidence was 100%, so I did it without asking." },
      { label: "Result", text: "healthy and stable 25 s after the fix." },
    ],
  },
  {
    id: "zombie-ask",
    tone: "ask",
    headline: "🟡 memory-zombie in crypt needs your OK",
    lines: [
      { label: "What happened", text: "The container was killed for going over its 64Mi limit." },
      { label: "What I want to do", text: "Raise the memory limit from 64Mi to 128Mi." },
      { label: "Why I ask", text: "A memory limit change is medium risk, and medium risk always waits for a human." },
    ],
    buttons: true,
  },
  {
    id: "zombie-approved",
    tone: "approved",
    headline: "✅ Approved by Ada (Telegram).",
    lines: [{ text: "Applying the fix now; I will report back here." }],
    reply: true,
  },
  {
    id: "zombie-fixed",
    tone: "fixed",
    headline: "✅ memory-zombie in crypt is healthy again",
    lines: [
      { label: "What I did", text: "I raised the memory limit from 64Mi to 128Mi, as approved by Ada." },
      { label: "Result", text: "healthy and stable 25 s after the fix." },
    ],
    reply: true,
  },
  {
    id: "wraith-human",
    tone: "human",
    headline: "🔴 crash-wraith in crypt needs a human",
    lines: [
      { label: "Why I am not fixing it", text: "It exits by itself with code 1; a restart cannot help." },
      { text: "I changed nothing." },
    ],
  },
];

export interface Fact {
  value: number;
  decimals?: number;
  prefix?: string;
  suffix: string;
  label: string;
}

/** Only measured or counted facts (spec R3.5, Property 2). */
export const FACTS: Fact[] = [
  { value: 25, prefix: "≈", suffix: " s", label: "from a fix to verified healthy, measured on a real cluster" },
  { value: 4, suffix: "", label: "actions it may ever take; nothing else can run" },
  { value: 2, suffix: "×", label: "the most one fix may raise a memory limit or a replica count" },
  { value: 1700, suffix: "+", label: "automated tests behind every change" },
];

export interface Step {
  name: string;
  text: string;
}

/** The pipeline, with the one name used everywhere. */
export const PIPELINE: Step[] = [
  { name: "Detect", text: "Prometheus sees an app break; Alertmanager calls Argus." },
  { name: "Investigate", text: "Pods, logs, events, revisions and metrics: the evidence, secrets removed." },
  { name: "Approve", text: "Low risk runs by itself. Anything bigger asks you in Telegram." },
  { name: "Fix", text: "One allowlisted patch, at most once, inside its bounds." },
  { name: "Verify", text: "Watches the app until it is healthy, or tells you it is not." },
];

/** The incident log in the terminal: memory-zombie, from alert to verified fix. */
export const LOG: { text: string; tone: "cmd" | "ok" | "wait" | "done" }[] = [
  { text: "alert  ArgusContainerOOMKilled  memory-zombie  (crypt)", tone: "cmd" },
  { text: "✔ evidence   OOMKilled ×3 · limit 64Mi · exit code 137", tone: "ok" },
  { text: "✔ diagnosis  out of memory · confidence 1.00", tone: "ok" },
  { text: "✔ guardrails set_memory_limit 64Mi → 128Mi · at most 2× · medium risk", tone: "ok" },
  { text: "⏸ waiting    asked in Telegram: approve or reject", tone: "wait" },
  { text: "✔ approved   by Ada (Telegram)", tone: "ok" },
  { text: "✔ patched    Deployment memory-zombie · field manager argus-agent", tone: "ok" },
  { text: "✔ verified   healthy and stable 25.1 s after the fix", tone: "ok" },
  { text: "✔ resolved   report written · told in the same thread", tone: "done" },
];

export interface Rule {
  title: string;
  text: string;
}

/** What makes a live fix safe (spec R3.4): each rule is enforced in code. */
export const SAFETY: Rule[] = [
  {
    title: "Small things alone, big things ask",
    text: "Restarts and scale-ups run by themselves. Memory, rollbacks and anything medium or high risk always wait for a human.",
  },
  {
    title: "Four actions, nothing else",
    text: "Restart, roll back, scale up, raise a memory limit. The model can suggest anything; only these can run.",
  },
  {
    title: "Never the wrong restart",
    text: "A crash loop is never restarted (Kubernetes already does), and neither is a pod that is running and ready.",
  },
  {
    title: "Bounded and at most once",
    text: "One fix at most doubles a limit, each write is claimed before it is made, and a second fix within 30 minutes asks first.",
  },
  {
    title: "Secrets never leave",
    text: "Tokens, passwords and keys are redacted from logs, prompts and every message before anything is stored or sent.",
  },
  {
    title: "Dry run by default",
    text: "Out of the box Argus only reads. Live fixes need DRY_RUN=false and an access code; in a cluster it runs with least-privilege RBAC.",
  },
];

export const BUILT_WITH = [
  "Kubernetes",
  "Prometheus",
  "Alertmanager",
  "LangGraph",
  "FastAPI",
  "OpenAI via OpenRouter",
  "Telegram",
  "Slack",
  "React",
  "Magic UI",
  "Kiro",
];
