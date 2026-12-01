import { Marquee } from "@/components/magicui/marquee";

import { BUILT_WITH } from "./content";
import { SectionGif } from "./SectionGif";

/** What Argus is made of, drifting past like a row of logos, in words. */
export function BuiltWith() {
  return (
    <section aria-labelledby="built-title" className="group/tools relative py-16 sm:py-20">
      <h2 id="built-title" className="mx-auto w-fit text-sm font-medium text-faint">
        Built with
      </h2>
      <div className="relative mx-auto mt-8 max-w-6xl [mask-image:linear-gradient(to_right,transparent,black_12%,black_88%,transparent)] min-[1360px]:group-has-[[data-section-gif]]/tools:max-w-[69rem]">
        <Marquee pauseOnHover className="[--duration:45s] [--gap:3rem]">
          <ul className="flex gap-12">
            {BUILT_WITH.map((name) => (
              <li
                key={name}
                className="text-lg font-semibold tracking-[-0.02em] whitespace-nowrap text-faint transition-colors duration-200 hover:text-signal"
              >
                {name}
              </li>
            ))}
          </ul>
        </Marquee>
      </div>
      <SectionGif section="built" />
    </section>
  );
}
