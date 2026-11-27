import { NumberTicker } from "@/components/magicui/number-ticker";

import { FACTS } from "./content";
import { SectionGif } from "./SectionGif";

/** Four facts, each measured or counted (spec R3.5). */
export function Numbers() {
  return (
    <section aria-label="Argus in numbers" className="group/numbers relative border-b border-border bg-background">
      <dl className="mx-auto grid max-w-6xl grid-cols-2 gap-x-6 gap-y-10 px-4 py-16 sm:px-6 max-lg:group-has-[[data-section-gif]]/numbers:pb-8 lg:grid-cols-4 lg:divide-x lg:divide-border lg:max-[1360px]:group-has-[[data-section-gif]]/numbers:pt-28">
        {FACTS.map((fact) => (
          <div
            key={fact.label}
            className="flex flex-col-reverse justify-end gap-2 lg:px-8 lg:first:pl-0"
          >
            <dt className="text-sm leading-snug text-muted-foreground">{fact.label}</dt>
            <dd className="text-4xl font-semibold tracking-[-0.03em] text-foreground sm:text-5xl">
              <span className="sr-only">
                {fact.prefix ?? ""}
                {fact.value.toLocaleString("en-US")}
                {fact.suffix}
              </span>
              <span aria-hidden="true">
                {fact.prefix}
                <NumberTicker
                  value={fact.value}
                  decimalPlaces={fact.decimals ?? 0}
                  className="tracking-[-0.03em] text-foreground"
                />
                {fact.suffix}
              </span>
            </dd>
          </div>
        ))}
      </dl>
      <SectionGif section="numbers" className="mt-0 max-lg:pb-8" />
    </section>
  );
}
