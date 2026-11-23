import { useSyncExternalStore } from "react";

/**
 * The one switch for motion on the landing page (spec phase-5-landing R4.1).
 *
 * True when the visitor asked their system for reduced motion: then nothing
 * moves, and every component shows its final state at once. Read live, so a
 * change in the system setting applies without a reload. False where the
 * browser cannot tell (no matchMedia).
 */
const QUERY = "(prefers-reduced-motion: reduce)";

function subscribe(onChange: () => void): () => void {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return () => {};
  }
  const list = window.matchMedia(QUERY);
  list.addEventListener("change", onChange);
  return () => list.removeEventListener("change", onChange);
}

function prefersReducedMotion(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia(QUERY).matches
  );
}

export function useReducedMotion(): boolean {
  return useSyncExternalStore(subscribe, prefersReducedMotion, () => false);
}
