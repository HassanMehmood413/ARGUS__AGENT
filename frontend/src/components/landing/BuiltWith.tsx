import { Marquee } from "@/components/magicui/marquee";

import { BUILT_WITH } from "./content";

/** What Argus is made of, drifting past. */
export function BuiltWith() {
  return (
    <section aria-labelledby="built-title" className="border-y border-white/5 bg-card/40 py-14">
      <h2
        id="built-title"
        className="text-center text-sm font-semibold tracking-widest text-muted-foreground uppercase"
      >
        Built with
      </h2>
      <div className="relative mt-6 [mask-image:linear-gradient(to_right,transparent,black_12%,black_88%,transparent)]">
        <Marquee pauseOnHover className="[--duration:35s]">
          <ul className="flex gap-4">
            {BUILT_WITH.map((name) => (
              <li
                key={name}
                className="rounded-full border border-white/10 bg-white/[0.03] px-5 py-2 text-sm whitespace-nowrap text-foreground/85"
              >
                {name}
              </li>
            ))}
          </ul>
        </Marquee>
      </div>
    </section>
  );
}
