/**
 * Shown on the card of the app Argus is investigating right now.
 *
 * A plain placeholder in this phase (spec R8.5): two circles. The animated
 * eyes arrive with the haunted UI in Phase 5.
 */
export function ArgusEyes() {
  return (
    <span
      role="status"
      aria-label="Argus is investigating this app"
      className="inline-flex items-center gap-1"
    >
      <span
        aria-hidden="true"
        className="flex h-7 w-7 items-center justify-center rounded-full border border-ghost-white"
      >
        👁
      </span>
      <span
        aria-hidden="true"
        className="flex h-7 w-7 items-center justify-center rounded-full border border-ghost-white"
      >
        👁
      </span>
    </span>
  );
}
