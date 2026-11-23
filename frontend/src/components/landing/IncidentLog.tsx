import { CheckCheck } from "lucide-react";

import { AnimatedSpan, Terminal, TypingAnimation } from "@/components/magicui/terminal";
import { cn } from "@/lib/utils";

import { LOG } from "./content";

const TONE = {
  cmd: "text-foreground",
  ok: "text-ecto",
  wait: "text-pumpkin",
  done: "text-spectral",
} as const;

const POINTS = [
  "Every step is in the incident's timeline, with who approved and when.",
  "The Deployment before and after each change, field by field.",
  "A fix counts only when the app stays healthy, without a restart, for 20 seconds.",
];

/** One incident, start to finish, as the log tells it. */
export function IncidentLog() {
  const [first, ...rest] = LOG;
  return (
    <section aria-labelledby="log-title" className="relative py-24 sm:py-32">
      <div className="mx-auto grid max-w-6xl items-center gap-12 px-4 sm:px-6 lg:grid-cols-2">
        <div>
          <p className="text-sm font-semibold tracking-widest text-ecto uppercase">
            One incident, start to finish
          </p>
          <h2
            id="log-title"
            className="mt-3 text-3xl font-bold tracking-tight text-balance sm:text-4xl"
          >
            It shows its work. And it proves the fix worked.
          </h2>
          <p className="mt-5 text-lg leading-relaxed text-muted-foreground">
            memory-zombie on our test cluster: killed for using more than 64Mi. Argus found it,
            asked, raised the limit once, and watched the new pod until it was really healthy.
          </p>
          <ul className="mt-7 space-y-3">
            {POINTS.map((point) => (
              <li key={point} className="flex gap-3 text-sm text-foreground/90">
                <CheckCheck aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-ecto" />
                {point}
              </li>
            ))}
          </ul>
        </div>

        <Terminal className="h-auto max-h-none max-w-none self-center bg-[#05060a] font-mono shadow-[0_0_60px_-20px_rgba(74,222,128,0.35)]">
          {first && (
            <TypingAnimation duration={28} className="whitespace-pre-wrap text-foreground">
              {`$ ${first.text}`}
            </TypingAnimation>
          )}
          {rest.map((line) => (
            <AnimatedSpan key={line.text} className={cn("text-[13px] whitespace-pre-wrap", TONE[line.tone])}>
              {line.text}
            </AnimatedSpan>
          ))}
        </Terminal>
      </div>
    </section>
  );
}
