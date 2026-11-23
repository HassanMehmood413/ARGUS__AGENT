import { MessageSquareText, ShieldCheck, UserRound, Workflow } from "lucide-react";

import { MagicCard } from "@/components/magicui/magic-card";

import { ESCALATED, NOTICES } from "./content";
import { NoticeCard } from "./NoticeCard";

const POINTS = [
  {
    icon: MessageSquareText,
    title: "It tells you what it did",
    text: "Every incident gets one message in plain words: what happened, what Argus changed, and how the app is now.",
    notice: NOTICES[0],
  },
  {
    icon: ShieldCheck,
    title: "It asks before anything major",
    text: "A memory limit, a rollback, a second fix within 30 minutes: Argus says what it wants to do and why it asks. You tap Approve or Reject.",
    notice: NOTICES[1],
  },
  {
    icon: Workflow,
    title: "It answers in the same thread",
    text: "Your tap is answered at once, and the result follows as a reply. Only you can press the buttons; a press is recorded like a decision on the dashboard.",
    notice: NOTICES[3],
  },
  {
    icon: UserRound,
    title: "It says when it cannot help",
    text: "A bug in the app, a failure it does not know, a fix that would not help: Argus says why it is not fixing it, changes nothing, and hands it to you.",
    notice: ESCALATED,
  },
];

/** The conversation, explained: what Argus says, when it asks, how it answers. */
export function TelegramSection() {
  return (
    <section
      id="telegram"
      aria-labelledby="telegram-title"
      className="relative border-y border-border bg-paper py-24 sm:py-32"
    >
      <div className="mx-auto max-w-6xl px-4 sm:px-6">
        <p className="text-sm font-medium text-signal-ink">In your pocket</p>
        <h2
          id="telegram-title"
          className="mt-3 max-w-3xl text-3xl font-semibold tracking-[-0.025em] text-balance text-foreground sm:text-[2.6rem] sm:leading-[1.1]"
        >
          A colleague on Telegram, not a wall of alerts.
        </h2>
        <p className="mt-5 max-w-3xl text-lg leading-relaxed text-muted-foreground">
          Argus talks to you the way a good on-call engineer would: briefly, honestly, and only
          when it has something to say. Slack gets the same messages.
        </p>

        <ul className="mt-14 grid gap-6 md:grid-cols-2">
          {POINTS.map((point) => (
            <li key={point.title} className="rounded-2xl">
              <MagicCard
                className="h-full rounded-2xl [&>div:last-child]:h-full"
                gradientFrom="#ea580c"
                gradientTo="#fdba74"
                gradientColor="#fff7ed"
                gradientOpacity={0.9}
              >
                <div className="flex h-full flex-col gap-4 p-6 sm:p-7">
                  <span className="grid size-10 place-items-center rounded-xl bg-muted text-foreground">
                    <point.icon aria-hidden="true" className="size-5" />
                  </span>
                  <h3 className="text-lg font-semibold text-foreground">{point.title}</h3>
                  <p className="text-sm leading-relaxed text-muted-foreground">{point.text}</p>
                  {point.notice && (
                    <div aria-hidden="true" className="mt-auto pt-2">
                      <NoticeCard notice={point.notice} />
                    </div>
                  )}
                </div>
              </MagicCard>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
