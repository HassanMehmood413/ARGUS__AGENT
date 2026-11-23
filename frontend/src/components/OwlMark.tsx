import type { SVGProps } from "react";

/**
 * Argus's mark: an owl, the one that keeps watch so you do not have to.
 *
 * Drawn in Lucide's style (24 × 24, round strokes in currentColor), so it sits
 * with the other icons; Lucide has no owl. Readable down to 16 px: ear tufts,
 * a wide body, ring eyes and a beak. Decorative unless given a title.
 */
export function OwlMark({
  title,
  eyes,
  strokeWidth = 1.75,
  ...props
}: SVGProps<SVGSVGElement> & {
  title?: string;
  /** A colour for the eyes (the brand's pumpkin orange); the stroke colour otherwise. */
  eyes?: string;
}) {
  const eye = eyes ?? "currentColor";
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={strokeWidth}
      strokeLinecap="round"
      strokeLinejoin="round"
      role={title ? "img" : undefined}
      aria-hidden={title ? undefined : true}
      {...props}
    >
      {title && <title>{title}</title>}
      {/* Ear tufts, the top of the head, and the body. */}
      <path d="M5 3l2.2 2.6c3.1-1.1 6.5-1.1 9.6 0L19 3c1.4 3 1.6 6.4.9 9.6C18.9 17.4 15.8 21 12 21s-6.9-3.6-7.9-8.4C3.4 9.4 3.6 6 5 3Z" />
      {/* The eyes, wide open. */}
      <circle cx="8.9" cy="10.6" r="2.4" stroke={eye} />
      <circle cx="15.1" cy="10.6" r="2.4" stroke={eye} />
      <circle cx="8.9" cy="10.6" r="0.9" fill={eye} stroke="none" />
      <circle cx="15.1" cy="10.6" r="0.9" fill={eye} stroke="none" />
      {/* The beak. */}
      <path d="m10.9 14.1 1.1 1.5 1.1-1.5" />
    </svg>
  );
}
