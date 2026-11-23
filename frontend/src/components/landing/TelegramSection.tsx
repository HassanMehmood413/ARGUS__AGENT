import { MessageSquareText, ShieldCheck, Workflow } from "lucide-react";

import { MagicCard } from "@/components/magicui/magic-card";

import { CHAT } from "./content";

const POINTS = [
  {
    icon: MessageSquareText,
    title: "It tells you what it did",
    text: "Every incident gets one message in plain words: what happened, what Argus changed, and how the app is now.",
    message: CHAT[0],
  },
  {
    icon: ShieldCheck,
    title: "It asks before anything major",
    text: "A memory limit, a rollback, a second fix within 30 minutes: Argus says what it wants to do and why it asks. You tap Approve or Reject.",
    message: CHAT[1],
  },
  {
    icon: Workflow,
    title: "It answers in the same thread",
    text: "Your tap is answered at once, and the result follows as a reply. Only you can press the buttons; a press is recorded like a decision on the dashboard.",
    message: CHAT[3],
  },
];

/** The conversation, explained: what Argus says, when it asks, how it answers. */
export function TelegramSection() {
  return (
    <section id="telegram" aria-labelledby="telegram-title" className="relative py-24 sm:py-32">
      <div className="mx-auto max-w-6xl px-4 sm:px-6">
        <p className="text-sm font-semibold tracking-widest text-ecto uppercase">In your pocket</p>
        <h2
          id="telegram-title"
          className="mt-3 max-w-3xl text-3xl font-bold tracking-tight text-balance sm:text-4xl"
        >
          A colleague on Telegram, not a wall of alerts.
        </h2>
        <p className="mt-5 max-w-3xl text-lg leading-relaxed text-muted-foreground">
          Argus talks to you the way a good on-call engineer would: briefly, honestly, and only
          when it has something to say. Slack gets the same messages.
        </p>

        <ul className="mt-14 grid gap-6 lg:grid-cols-3">
          {POINTS.map((point) => (
            <li key={point.title} className="rounded-3xl">
              <MagicCard
                className="h-full rounded-3xl [&>div:last-child]:h-full"
                gradientFrom="#a78bfa"
                gradientTo="#4ade80"
                gradientColor="#1b1630"
              >
                <div className="flex h-full flex-col gap-4 p-6">
                  <point.icon aria-hidden="true" className="size-6 text-spectral" />
                  <h3 className="text-lg font-semibold">{point.title}</h3>
                  <p className="text-sm leading-relaxed text-muted-foreground">{point.text}</p>
                  {point.message && (
                    <div
                      aria-hidden="true"
                      className="mt-auto rounded-2xl rounded-bl-md bg-[#182533] p-3 text-xs leading-snug text-[#e9eef5]"
                    >
                      <p className="font-semibold">{point.message.headline}</p>
                      {point.message.lines.slice(0, 2).map((line) => (
                        <p key={line.text} className="mt-1">
                          {line.label && <span className="font-semibold">{line.label}: </span>}
                          {line.text}
                        </p>
                      ))}
                      {point.message.buttons && (
                        <div className="mt-2 grid grid-cols-2 gap-1 font-medium">
                          <span className="rounded-lg bg-[#2b5278]/80 py-1.5 text-center">✅ Approve</span>
                          <span className="rounded-lg bg-[#2b5278]/80 py-1.5 text-center">❌ Reject</span>
                        </div>
                      )}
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
