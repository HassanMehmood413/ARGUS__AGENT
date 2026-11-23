import { NumberTicker } from "@/components/magicui/number-ticker";

import { FACTS } from "./content";

/** Four facts, each measured or counted (spec R3.5). */
export function Numbers() {
  return (
    <section aria-label="Argus in numbers" className="border-y border-white/5 bg-card/60">
      <dl className="mx-auto grid max-w-6xl grid-cols-2 gap-x-6 gap-y-10 px-4 py-14 sm:px-6 lg:grid-cols-4">
        {FACTS.map((fact) => (
          <div key={fact.label} className="flex flex-col-reverse gap-2">
            <dt className="text-sm leading-snug text-muted-foreground">{fact.label}</dt>
            <dd className="text-4xl font-bold tracking-tight sm:text-5xl">
              <span className="sr-only">
                {fact.prefix ?? ""}
                {fact.value.toLocaleString("en-US")}
                {fact.suffix}
              </span>
              <span aria-hidden="true" className="bg-gradient-to-br from-white to-spectral bg-clip-text text-transparent">
                {fact.prefix}
                <NumberTicker
                  value={fact.value}
                  decimalPlaces={fact.decimals ?? 0}
                  className="tracking-tight text-transparent dark:text-transparent"
                />
                {fact.suffix}
              </span>
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
