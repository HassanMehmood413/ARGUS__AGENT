import { cn } from "../../lib/utils";

/**
 * The owl's eyes, open over a grave Argus is working on. They blink now and
 * then; with reduced motion they simply stay open. Decorative: the grave says
 * in words what Argus is doing.
 */
export function OwlEyes({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 44 18"
      aria-hidden="true"
      data-testid="owl-eyes"
      className={cn("h-[18px] w-11 text-signal", className)}
    >
      <g className="animate-owl-blink [transform-box:fill-box] [transform-origin:center]">
        <circle cx="11" cy="9" r="7" fill="currentColor" fillOpacity="0.16" />
        <circle cx="11" cy="9" r="7" fill="none" stroke="currentColor" strokeWidth="1.5" />
        <circle cx="11" cy="9" r="2.6" fill="currentColor" />
        <circle cx="33" cy="9" r="7" fill="currentColor" fillOpacity="0.16" />
        <circle cx="33" cy="9" r="7" fill="none" stroke="currentColor" strokeWidth="1.5" />
        <circle cx="33" cy="9" r="2.6" fill="currentColor" />
      </g>
    </svg>
  );
}
