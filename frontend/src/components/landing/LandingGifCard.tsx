import { motion, useInView } from "motion/react";
import { useRef } from "react";

import { useReducedMotion } from "@/lib/motion";
import { useMediaQuery } from "@/lib/useMediaQuery";

export const GIF_GUTTER = "[--gif-gutter:calc((100%_-_72rem)/2)] [--gif-width:clamp(6.75rem,calc(var(--gif-gutter)_-_0.75rem),10rem)] [--gif-offset:max(0.5rem,calc(var(--gif-gutter)_-_var(--gif-width)))]";

export function useLandingGifs() {
  const desktop = useMediaQuery("(min-width: 1024px)");
  const reducedMotion = useReducedMotion();
  return desktop && !reducedMotion;
}

export function LandingGifCard({
  id,
  title,
  caption,
  position,
  tone = "light",
  delay = 0,
}: {
  id: string;
  title: string;
  caption: string;
  position: string;
  tone?: "light" | "dark";
  delay?: number;
}) {
  const card = useRef<HTMLElement>(null);
  const nearby = useInView(card, { margin: "160px 0px" });

  return (
    <motion.figure
      ref={card}
      aria-hidden="true"
      data-landing-gif
      data-tone={tone}
      animate={nearby ? { y: [0, -7, 0] } : { y: 0 }}
      transition={nearby ? { duration: 6, delay, repeat: Infinity, ease: "easeInOut" } : { duration: 0 }}
      className={`group/gif pointer-events-none absolute w-[6.5rem] overflow-hidden rounded-lg border border-stone-200 bg-white shadow-[0_12px_30px_-10px_rgba(41,37,36,0.24)] data-[tone=dark]:border-white/20 data-[tone=dark]:bg-stone-900 min-[1360px]:w-(--gif-width) min-[1360px]:rounded-xl ${position}`}
    >
      <figcaption className="flex h-5 items-center gap-1.5 border-b border-stone-200 bg-stone-50 px-1.5 group-data-[tone=dark]/gif:border-white/15 group-data-[tone=dark]/gif:bg-stone-900 min-[1360px]:h-6 min-[1440px]:px-2">
        <span className="size-1.5 shrink-0 rounded-full bg-signal min-[1440px]:shadow-[9px_0_#d6d3d1,18px_0_#e7e5e4]" />
        <span className="text-[10px] font-medium whitespace-nowrap text-stone-700 group-data-[tone=dark]/gif:text-stone-100 min-[1440px]:ml-[18px] min-[1440px]:text-[11px]">
          {caption}
        </span>
      </figcaption>
      <div className="aspect-video bg-stone-100 group-data-[tone=dark]/gif:bg-stone-800 min-[1360px]:aspect-[4/3]">
        {nearby && (
          <iframe
            src={`https://giphy.com/embed/${id}`}
            title={title}
            className="block size-full border-0"
            loading="lazy"
            tabIndex={-1}
            allow="autoplay"
            sandbox="allow-scripts allow-same-origin"
          />
        )}
      </div>
    </motion.figure>
  );
}
