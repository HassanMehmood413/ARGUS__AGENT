import { Ban, FlaskConical, Gauge, KeyRound, ListChecks, ShieldCheck } from "lucide-react";

import { BorderBeam } from "@/components/magicui/border-beam";
import { MagicCard } from "@/components/magicui/magic-card";

import { SAFETY } from "./content";

const ICONS = [ShieldCheck, ListChecks, Ban, Gauge, KeyRound, FlaskConical];

/** Why it is safe to let Argus touch a cluster: each rule is enforced in code. */
export function Safety() {
  return (
    <section id="safety" aria-labelledby="safety-title" className="relative py-24 sm:py-32">
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-x-0 top-1/3 mx-auto h-72 max-w-4xl rounded-full bg-spectral-deep/10 blur-[120px]"
      />
      <div className="relative mx-auto max-w-6xl px-4 sm:px-6">
        <p className="text-sm font-semibold tracking-widest text-spectral uppercase">Safety first</p>
        <h2
          id="safety-title"
          className="mt-3 max-w-3xl text-3xl font-bold tracking-tight text-balance sm:text-4xl"
        >
          Why you can let it touch your cluster.
        </h2>
        <p className="mt-5 max-w-3xl text-lg leading-relaxed text-muted-foreground">
          The model may suggest anything. What runs is decided by rules in code, checked by more
          than 1,700 tests, and proven on a real cluster.
        </p>

        <ul className="mt-14 grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
          {SAFETY.map((rule, index) => {
            const Icon = ICONS[index] ?? ShieldCheck;
            return (
              <li key={rule.title} className="relative overflow-hidden rounded-3xl">
                <MagicCard
                  className="h-full rounded-3xl [&>div:last-child]:h-full"
                  gradientFrom="#a78bfa"
                  gradientTo="#fb923c"
                  gradientColor="#1b1630"
                >
                  <div className="flex h-full flex-col gap-3 p-6">
                    <span className="grid size-11 place-items-center rounded-xl bg-white/5 ring-1 ring-white/10">
                      <Icon aria-hidden="true" className="size-5 text-spectral" />
                    </span>
                    <h3 className="text-lg font-semibold">{rule.title}</h3>
                    <p className="text-sm leading-relaxed text-muted-foreground">{rule.text}</p>
                  </div>
                </MagicCard>
                {index === 0 && <BorderBeam size={120} duration={8} colorFrom="#a78bfa" colorTo="#fb923c" />}
              </li>
            );
          })}
        </ul>
      </div>
    </section>
  );
}
