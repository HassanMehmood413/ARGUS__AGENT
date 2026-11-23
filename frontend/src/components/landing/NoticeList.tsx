import { AnimatedList } from "@/components/magicui/animated-list";
import { OwlMark } from "@/components/OwlMark";
import { cn } from "@/lib/utils";

import { NOTICES, type Notice } from "./content";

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
        "w-full rounded-2xl border bg-card p-4 text-left shadow-[0_1px_2px_rgba(12,10,9,0.04),0_12px_28px_-18px_rgba(12,10,9,0.25)]",
        asks ? "border-orange-200" : "border-border",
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

/**
 * The hero's picture: Argus's messages arriving, newest on top, as
 * Magic UI's notification list shows them. It plays once and then stays still
 * (no endless motion next to text); with reduced motion, all at once.
 */
export function NoticeList({ className }: { className?: string }) {
  return (
    <figure className={cn("relative w-full", className)}>
      <div
        aria-hidden="true"
        className="absolute -inset-10 -z-10 bg-[radial-gradient(55%_55%_at_50%_35%,rgba(234,88,12,0.09),transparent_70%)]"
      />
      {/* Tall enough for the three newest messages on a phone, all four on a desktop. */}
      <div className="relative h-[600px] overflow-clip rounded-3xl border border-border bg-paper/80 p-4 shadow-[0_30px_60px_-40px_rgba(12,10,9,0.35)] backdrop-blur-sm sm:p-5">
        <AnimatedList delay={1900} className="gap-3">
          {NOTICES.map((notice) => (
            <NoticeCard key={notice.id} notice={notice} />
          ))}
        </AnimatedList>
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-x-0 bottom-0 h-14 bg-gradient-to-t from-paper to-transparent"
        />
      </div>
      <figcaption className="sr-only">
        Argus's messages in Telegram: frozen-specter fixed by itself;
        memory-zombie needs your approval, with Approve and Reject; approved, applying the fix;
        memory-zombie healthy again.
      </figcaption>
    </figure>
  );
}
