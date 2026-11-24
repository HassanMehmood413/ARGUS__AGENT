import { OwlMark } from "@/components/OwlMark";
import { cn } from "@/lib/utils";

import type { Notice } from "./content";

/** The plain labels of the state language (steering design.md). */
const LABEL: Record<Notice["kind"], string> = {
  fixed: "Fixed",
  ask: "Needs your approval",
  approved: "Applying fix",
  human: "Needs a human",
};

/** One of Argus's Telegram messages, as a notification card. */
export function NoticeCard({ notice, className }: { notice: Notice; className?: string }) {
  const asks = notice.kind === "ask";
  return (
    <div
      className={cn(
        // Grey at rest; the section gives it its orange border when the card it sits
        // in has its turn (the owner's choice), so the colour change is a transition.
        "w-full rounded-2xl border border-border bg-card p-4 text-left shadow-[0_1px_2px_rgba(12,10,9,0.04),0_12px_28px_-18px_rgba(12,10,9,0.25)] transition-colors duration-300",
        className,
      )}
    >
      <div className="flex items-start gap-3">
        <span
          className={cn(
            "grid size-10 shrink-0 place-items-center rounded-xl",
            asks ? "bg-signal-soft text-signal-ink ring-1 ring-orange-200" : "bg-foreground text-white",
          )}
        >
          <OwlMark eyes={asks ? undefined : "#fb923c"} className="size-5" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex items-baseline justify-between gap-3">
            <p className="min-w-0 text-sm font-semibold break-words text-foreground">{notice.title}</p>
            <span className="shrink-0 text-xs whitespace-nowrap text-faint tabular-nums">
              {notice.time}
            </span>
          </div>
          <p className="mt-1 text-[13px] leading-snug text-muted-foreground">{notice.text}</p>
          <div className="mt-2.5 flex flex-wrap items-center gap-x-2 gap-y-1">
            <span
              className={cn(
                "rounded-full px-2 py-0.5 text-[11px] font-medium",
                asks ? "bg-signal-soft text-signal-ink" : "bg-muted text-muted-foreground",
              )}
            >
              {LABEL[notice.kind]}
            </span>
            <span className="text-[11px] text-faint">Argus · Telegram</span>
          </div>
          {notice.buttons && (
            <div aria-hidden="true" className="mt-3 grid grid-cols-2 gap-2 text-xs font-medium">
              <span className="rounded-lg bg-foreground py-1.5 text-center text-white">Approve</span>
              <span className="rounded-lg border border-border bg-white py-1.5 text-center text-foreground">
                Reject
              </span>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
