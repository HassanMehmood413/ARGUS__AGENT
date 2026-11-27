import { Ban, FlaskConical, Gauge, KeyRound, ListChecks, ShieldCheck } from "lucide-react";

import { cn } from "@/lib/utils";

import { SAFETY } from "./content";
import { SectionGif } from "./SectionGif";

const ICONS = [ShieldCheck, ListChecks, Ban, Gauge, KeyRound, FlaskConical];

/** Why it is safe to let Argus touch a cluster: each rule is enforced in code. */
export function Safety() {
  return (
    <section
      id="safety"
      aria-labelledby="safety-title"
      className="relative border-y border-border bg-paper py-24 sm:py-32"
    >
      <div className="mx-auto max-w-6xl px-4 sm:px-6">
        <p className="text-sm font-medium text-signal-ink">Safety first</p>
        <h2
          id="safety-title"
          className="mt-3 max-w-3xl text-3xl font-semibold tracking-[-0.025em] text-balance text-foreground sm:text-[2.6rem] sm:leading-[1.1]"
        >
          Why you can let it touch your cluster.
        </h2>
        <p className="mt-5 max-w-3xl text-lg leading-relaxed text-muted-foreground">
          The model may suggest anything. What runs is decided by rules in code, checked by more
          than 1,700 tests, and proven on a real cluster.
        </p>
        <SectionGif section="safety" className="px-0 sm:px-0" />

        {/* The lines between the rules are the list's own colour showing through the
            gaps: signal orange, like the tiles of "How it works" (the owner's choice). */}
        <ul className="mt-14 grid gap-px overflow-hidden rounded-2xl border border-signal bg-signal shadow-[0_18px_40px_-28px_rgba(234,88,12,0.45)] sm:grid-cols-2 lg:grid-cols-3">
          {SAFETY.map((rule, index) => {
            const Icon = ICONS[index] ?? ShieldCheck;
            const first = index === 0;
            return (
              <li
                key={rule.title}
                className="flex flex-col gap-3 bg-card p-6 transition-colors duration-200 hover:bg-paper sm:p-7"
              >
                <span
                  className={cn(
                    "grid size-10 place-items-center rounded-xl",
                    first ? "bg-signal-soft text-signal-ink ring-1 ring-orange-200" : "bg-muted text-foreground",
                  )}
                >
                  <Icon aria-hidden="true" className="size-5" />
                </span>
                <h3 className="mt-1 font-semibold text-foreground">{rule.title}</h3>
                <p className="text-sm leading-relaxed text-muted-foreground">{rule.text}</p>
              </li>
            );
          })}
        </ul>
      </div>
    </section>
  );
}
