import { OwlEyes } from "./dashboard/OwlEyes";

/** Shown on the case file of the app Argus is working on right now. */
export function ArgusEyes() {
  return (
    <span role="status" aria-label="Argus is investigating this app" className="inline-flex">
      <OwlEyes />
    </span>
  );
}
