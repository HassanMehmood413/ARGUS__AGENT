/**
 * The dashboard's two kinds of button. Every one is at least 44 px tall, so it
 * is easy to hit on a phone. Orange fills only what needs a person's decision.
 */

/** The one thing a person should do here: review a fix. Ink on orange, 8.7:1. */
export const BUTTON_PRIMARY =
  "inline-flex min-h-11 items-center justify-center gap-2 rounded-full bg-signal px-4 text-sm font-semibold text-background transition-colors duration-150 hover:bg-signal-ink cursor-pointer";

/** Everything else: open a case file, go somewhere, unlock. */
export const BUTTON_QUIET =
  "inline-flex min-h-11 items-center justify-center gap-2 rounded-full border border-border px-4 text-sm font-medium text-foreground transition-colors duration-150 hover:border-faint hover:bg-foreground/5 cursor-pointer";
