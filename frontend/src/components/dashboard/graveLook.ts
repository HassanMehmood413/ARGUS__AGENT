/**
 * How each grave state looks (spec phase-5-haunted-ui, Visual system): an icon,
 * the state in plain words, and one of four tones. The state is always said in
 * words; the icon and the tone only make it quicker to see.
 */

import {
  Ban,
  CircleCheck,
  FileSearch,
  Flame,
  Hand,
  LoaderCircle,
  type LucideIcon,
  MemoryStick,
  PackageX,
  ScanEye,
  Skull,
  Snowflake,
  Stamp,
  TriangleAlert,
  Wrench,
} from "lucide-react";

import type { GraveState } from "../../types/apps";
import type { IncidentStatus, Severity } from "../../types/incident";

/**
 * - calm: nothing to do.
 * - active: Argus is working on it; the owl's eyes are open over the grave.
 * - attention: a fix waits for a person; the only tone that fills with orange.
 * - broken: something is wrong; fog rises from the ground.
 */
export type GraveTone = "calm" | "active" | "attention" | "broken";

export interface GraveLook {
  icon: LucideIcon;
  words: string;
  tone: GraveTone;
}

export const GRAVE_LOOK: Record<GraveState, GraveLook> = {
  healthy: { icon: Flame, words: "Healthy", tone: "calm" },
  resolved: { icon: CircleCheck, words: "Fixed", tone: "calm" },
  starting: { icon: LoaderCircle, words: "Starting", tone: "calm" },
  investigating: { icon: FileSearch, words: "Investigating", tone: "active" },
  fixing: { icon: Wrench, words: "Applying fix", tone: "active" },
  verifying: { icon: ScanEye, words: "Checking the fix", tone: "active" },
  awaiting_approval: { icon: Stamp, words: "Needs your approval", tone: "attention" },
  needs_human: { icon: Hand, words: "Needs a human", tone: "broken" },
  crash_loop: { icon: Skull, words: "Crash loop", tone: "broken" },
  out_of_memory: { icon: MemoryStick, words: "Out of memory", tone: "broken" },
  bad_release: { icon: PackageX, words: "Bad release", tone: "broken" },
  not_responding: { icon: Snowflake, words: "Not responding", tone: "broken" },
  unhealthy: { icon: TriangleAlert, words: "Unhealthy", tone: "broken" },
};

/** What a person asks first: does anything need me, is Argus on it, is anything broken. */
export type GraveGroup = "needsYou" | "atWork" | "broken" | "calm";

export const GROUPS: { group: GraveGroup; title: string; states: GraveState[] }[] = [
  { group: "needsYou", title: "Needs attention", states: ["awaiting_approval", "needs_human"] },
  { group: "atWork", title: "In progress", states: ["investigating", "fixing", "verifying"] },
  {
    group: "broken",
    title: "Unhealthy",
    states: ["crash_loop", "out_of_memory", "bad_release", "not_responding", "unhealthy"],
  },
  { group: "calm", title: "Normal", states: ["healthy", "resolved", "starting"] },
];

const GROUP_OF = new Map<GraveState, GraveGroup>(
  GROUPS.flatMap(({ group, states }) => states.map((state) => [state, group] as const)),
);

export function groupOf(state: GraveState): GraveGroup {
  return GROUP_OF.get(state) ?? "calm";
}

/** The fog over a broken grave: thicker the more severe. Full class names, for Tailwind. */
export const FOG_OPACITY: Record<Severity, string> = {
  low: "opacity-30",
  medium: "opacity-50",
  high: "opacity-75",
  critical: "opacity-100",
};

/**
 * The icon's circle in each tone: calm is grey, active orange, attention the
 * orange seal (the only fill), broken a white icon ringed in orange.
 */
export const TONE_ICON: Record<GraveTone, string> = {
  calm: "border border-border text-muted-foreground",
  active: "border border-signal/30 text-signal",
  attention: "bg-signal text-background",
  broken: "border-2 border-signal text-foreground",
};

/** The state's words in each tone. */
export const TONE_WORDS: Record<GraveTone, string> = {
  calm: "text-muted-foreground",
  active: "text-signal-ink",
  attention: "text-signal-ink",
  broken: "text-foreground",
};

/** An incident's status as a case file shows it: the icon and tone of the matching grave. */
export const STATUS_LOOK: Record<IncidentStatus, { icon: LucideIcon; tone: GraveTone }> = {
  pending: { icon: FileSearch, tone: "active" },
  investigating: { icon: FileSearch, tone: "active" },
  awaiting_approval: { icon: Stamp, tone: "attention" },
  fixing: { icon: Wrench, tone: "active" },
  verifying: { icon: ScanEye, tone: "active" },
  resolved: { icon: CircleCheck, tone: "calm" },
  rejected: { icon: Ban, tone: "calm" },
  escalated: { icon: Hand, tone: "broken" },
  failed: { icon: TriangleAlert, tone: "broken" },
};
