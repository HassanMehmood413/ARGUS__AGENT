/**
 * Every word and number of the landing page (spec phase-5-landing, design "Data
 * Models"), in one place so each can be checked against the code and the exit check.
 *
 * - The notifications are the Telegram messages Argus sent in the Phase 4 exit
 *   check on the kind cluster, shortened, with a stand-in approver's name.
 * - The terminal lines follow the backend's log of memory-zombie's incident.
 * - "With Argus" uses the durations measured in that run: the request a few seconds
 *   after the alert, the approval 3 s after the request, healthy 25 s after the fix.
 * - "Without Argus" is a typical incident fixed by hand, and says so.
 * - 3 AM is the pitch line's example of a bad moment; the rest of the page holds for
 *   any hour, as Argus does.
 */

export const PITCH = {
  problem: "Your cluster breaks at 3 AM.",
  promise: "Argus fixes it, and only wakes you when it matters.",
  summary:
    "Argus is an AI on-call agent for Kubernetes. When an app breaks, it reads the " +
    "evidence, finds the root cause, fixes what is safe by itself, asks you in Telegram or Slack " +
    "before anything risky, and checks that every fix really worked.",
  badge: "Built for Kiroween 2026",
  /** Shown after the badge from small screens up; the summary says it on a phone. */
  category: "AI on-call for Kubernetes",
};

/**
 * The failures Argus recognises, as Kubernetes names them. The fourth, a process
 * that hangs while its container runs, has no Kubernetes name; the hero says it
 * in words.
 */
export const FAILURES = ["OOMKilled", "ImagePullBackOff", "CrashLoopBackOff"];

export interface TimelineStep {
  /** Time since the alert, as the card's clock shows it. */
  at: string;
  text: string;
  /** A command typed by hand, shown as code. */
  command?: string;
}

/** A typical incident without Argus: fixed by hand. */
export const WITHOUT_ARGUS: TimelineStep[] = [
  { at: "0 min", text: "Your phone buzzes: memory-zombie is down. You drop what you were doing." },
  { at: "5 min", text: "Laptop, VPN, and the first command.", command: "kubectl get pods -n crypt" },
  { at: "12 min", text: "CrashLoopBackOff. The logs say nothing.", command: "kubectl logs --previous" },
  { at: "17 min", text: "There it is: OOMKilled, 64Mi limit.", command: "kubectl describe pod" },
  { at: "26 min", text: "Find the Deployment, raise the limit.", command: "kubectl edit deploy" },
  { at: "39 min", text: "Watch the rollout until it stays up." },
];

/** The same incident with Argus, with the durations of the exit check. */
export const WITH_ARGUS: TimelineStep[] = [
  { at: "0 s", text: "Alertmanager fires: memory-zombie OOMKilled." },
  { at: "5 s", text: "Root cause found: the 64Mi limit. Argus asks you in Telegram." },
  { at: "8 s", text: "You tap Approve." },
  { at: "34 s", text: "Healthy and stable. Argus says so in the same thread." },
];

/** How each side ends: the person's share of the work, and where the numbers come from. */
export const YOUR_PART = {
  without: { share: "All 39 minutes", note: "A typical incident, fixed by hand." },
  with: { share: "One tap, 3 seconds", note: "Measured on a real cluster." },
};

/** Another fix Argus made on its own the same day (a restart, low risk). */
export const MEANWHILE = {
  title: "Meanwhile, without bothering you:",
  text: "frozen-specter stopped answering. Argus restarted it by itself, as a restart is low risk, and checked it was healthy 25 s later. Its message waits until you look.",
};

export type NoticeKind = "fixed" | "ask" | "approved" | "human";

export interface Notice {
  id: string;
  kind: NoticeKind;
  /** What the message is about, in a few words. */
  title: string;
  /** The message, shortened from what Argus sent. */
  text: string;
  time: string;
  /** It asks for a decision: shown with Approve and Reject. */
  buttons?: boolean;
}

/**
 * Argus's messages in Telegram during the exit check, as notifications (the
 * owner chose Magic UI's notification list over a drawn phone), oldest first, with
 * the time since each arrived. Shortened; the approver's name is a stand-in.
 */
export const NOTICES: Notice[] = [
  {
    id: "specter-fixed",
    kind: "fixed",
    title: "frozen-specter is healthy again",
    text: "It stopped answering. I restarted it (low risk, so without asking). Healthy 25 s later.",
    time: "17m ago",
  },
  {
    id: "zombie-ask",
    kind: "ask",
    title: "memory-zombie needs your OK",
    text: "Killed for going over its 64Mi limit. I want to raise it to 128Mi: medium risk, so you decide.",
    time: "1m ago",
    buttons: true,
  },
  {
    id: "zombie-approved",
    kind: "approved",
    title: "Approved by Ada",
    text: "Applying the fix now; I will report back in this thread.",
    time: "1m ago",
  },
  {
    id: "zombie-fixed",
    kind: "fixed",
    title: "memory-zombie is healthy again",
    text: "Memory limit 64Mi → 128Mi, as approved. Healthy and stable 25 s after the fix.",
    time: "now",
  },
];

/**
 * The hero's 3D story, one caption per step (the timing is in cluster/story.ts).
 * A pod that stops answering gets a restart, which is low risk: Argus acts at once.
 * The ingress in the middle carries the traffic; Argus only watches and fixes.
 */
export const CLUSTER_STORY = [
  {
    title: "Traffic flows to every app",
    text: "The ingress spreads customer requests over four apps.",
  },
  {
    title: "A pod fails, traffic waits",
    text: "A payments pod stops answering, and the requests sent to it wait.",
  },
  {
    title: "Argus fixes it",
    text: "A restart is low risk, so Argus acts at once. No one is paged.",
  },
  {
    title: "Fixed, traffic flows",
    text: "The waiting requests go through, seconds later.",
  },
];

/**
 * The live status card over the scene: its words animate in at each beat of the
 * story (cluster/story.ts has the timing).
 */
export const CLUSTER_BEATS = {
  flowing: { title: "Traffic flowing", text: "All four apps healthy" },
  failure: { title: "Failure detected", text: "payments: a pod stopped answering" },
  waiting: { title: "Traffic waiting", text: "Requests to payments are on hold" },
  fixing: { title: "Argus fixing it", text: "Restarting the pod, low risk" },
  fixed: { title: "Fixed", text: "Traffic flowing again. No one paged." },
} as const;

/** The apps of the hero's cluster, as its app list names them. */
export const CLUSTER_APPS = ["checkout", "payments", "search", "cart"];
/** The app whose pod stops answering. */
export const FAILING_APP = "payments";

/** The other cards over the hero's scene. */
export const CLUSTER_CARDS = {
  traffic: { title: "Customer traffic", text: "through the ingress" },
  status: "App status",
};

/** What the status card says about an app. */
export const HEALTH_WORDS = {
  healthy: "Healthy",
  failing: "Not answering",
  restarting: "Restarting",
  recovered: "Recovered",
} as const;

/** What Argus says when it will not fix something: the exit check's escalation. */
export const ESCALATED: Notice = {
  id: "wraith-human",
  kind: "human",
  title: "crash-wraith needs a human",
  text: "It exits by itself with code 1; a restart cannot help. I changed nothing.",
  time: "4m ago",
};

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

export interface Party {
  /** The pipeline steps it takes part in, counted from 1 (PIPELINE). */
  steps: number[];
  title: string;
  text: string;
}

/** Who Argus works with, as the "How it works" diagram shows them. */
export const PARTIES = {
  alerts: { steps: [1], title: "Alertmanager", text: "Calls Argus the moment an app breaks." },
  model: { steps: [2], title: "The model", text: "Finds the root cause. Rules check its answer." },
  you: { steps: [3], title: "You", text: "Asked in Telegram or Slack before anything major." },
  cluster: {
    steps: [4, 5],
    title: "Kubernetes",
    text: "Evidence in, one bounded patch out, then a health check.",
  },
} satisfies Record<string, Party>;

/** The pipeline, with the one name used everywhere. */
export const PIPELINE: Step[] = [
  { name: "Detect", text: "Prometheus sees an app break; Alertmanager calls Argus." },
  { name: "Investigate", text: "Pods, logs, events, revisions and metrics: the evidence, secrets removed." },
  { name: "Approve", text: "Low risk runs by itself. Anything bigger asks you in Telegram or Slack." },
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
