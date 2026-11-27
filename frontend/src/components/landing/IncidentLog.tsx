import { type CSSProperties } from "react";
import { Check } from "lucide-react";

import { AnimatedSpan, Terminal, TypingAnimation } from "@/components/magicui/terminal";
import { cn } from "@/lib/utils";

import { LOG } from "./content";
import { SectionGif } from "./SectionGif";

const TONE = {
  cmd: "text-white",
  ok: "text-stone-300",
  wait: "text-orange-400",
  done: "font-medium text-white",
} as const;

/** The terminal is dark on the light page: its own background and line colours. */
const DARK_TERMINAL = {
  "--color-background": "#0c0a09",
  "--color-border": "#292524",
} as CSSProperties;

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
      <div className="mx-auto grid max-w-6xl items-center gap-12 px-4 sm:px-6 lg:grid-cols-[5fr_6fr]">
        <div>
          <p className="text-sm font-medium text-signal-ink">One incident, start to finish</p>
          <h2
            id="log-title"
            className="mt-3 text-3xl font-semibold tracking-[-0.025em] text-balance text-foreground sm:text-[2.6rem] sm:leading-[1.1]"
          >
            It shows its work. And it proves the fix worked.
          </h2>
          <p className="mt-5 text-lg leading-relaxed text-muted-foreground">
            memory-zombie on our test cluster: killed for using more than 64Mi. Argus found it,
            asked, raised the limit once, and watched the new pod until it was really healthy.
          </p>
          <ul className="mt-7 space-y-3">
            {POINTS.map((point) => (
              <li key={point} className="flex gap-3 text-sm text-foreground/85">
                <Check aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-signal" />
                {point}
              </li>
            ))}
          </ul>
        </div>

        <div style={DARK_TERMINAL}>
          <Terminal className="h-auto max-h-none max-w-none font-mono shadow-[0_30px_60px_-30px_rgba(12,10,9,0.55)]">
            {first && (
              <TypingAnimation duration={28} className="whitespace-pre-wrap text-white">
                {`$ ${first.text}`}
              </TypingAnimation>
            )}
            {rest.map((line) => (
              <AnimatedSpan
                key={line.text}
                className={cn("text-[12.5px] whitespace-pre-wrap", TONE[line.tone])}
              >
                {line.text}
              </AnimatedSpan>
            ))}
          </Terminal>
        </div>
      </div>
      <SectionGif section="incident" />
    </section>
  );
}
