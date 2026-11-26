import { cn } from "../../lib/utils";
import { GRAVE_LOOK, GROUPS, TONE_ICON } from "./graveLook";

/**
 * Every grave state, its icon and its words (spec phase-5-haunted-ui R1.6).
 * Always on the page, never behind a button.
 */
export function Legend({ className }: { className?: string }) {
  return (
    <section
      aria-labelledby="legend-heading"
      className={cn("rounded-2xl border border-border bg-paper p-5", className)}
    >
      <h2 id="legend-heading" className="text-sm font-semibold">
        Application status guide
      </h2>
      <div className="mt-4 grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-1">
        {GROUPS.map(({ group, title, states }) => (
          <div key={group}>
            <h3 className="text-xs font-medium tracking-wider text-faint uppercase">{title}</h3>
            <ul className="mt-2 flex flex-col gap-2">
              {states.map((state) => {
                const look = GRAVE_LOOK[state];
                const Icon = look.icon;
                return (
                  <li key={state} className="flex items-center gap-2.5 text-sm">
                    <span
                      className={cn(
                        "grid size-7 shrink-0 place-items-center rounded-full",
                        TONE_ICON[look.tone],
                      )}
                    >
                      <Icon aria-hidden="true" className="size-3.5" strokeWidth={2} />
                    </span>
                    <span>{look.words}</span>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
      </div>
    </section>
  );
}
