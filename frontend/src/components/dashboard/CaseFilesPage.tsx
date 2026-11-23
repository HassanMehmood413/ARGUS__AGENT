import { listIncidents } from "../../api/client";
import { usePageTitle } from "../../lib/usePageTitle";
import { useLiveResource } from "../../state/useLiveResource";
import { CaseFileList } from "./CaseFileList";

/** The case files page lists more than the graveyard (spec phase-5-haunted-ui). */
export const CASE_FILES_LIMIT = 200;

function loadCaseFiles() {
  return listIncidents(CASE_FILES_LIMIT);
}

/** Every investigation Argus has made, newest first (spec R1.8). */
export function CaseFilesPage() {
  usePageTitle("Case files");
  const { data, error, loading } = useLiveResource(loadCaseFiles);
  const incidents = data ?? [];

  return (
    <div className="flex flex-col gap-6">
      <header className="flex flex-col gap-2">
        <h1 className="font-serif text-4xl tracking-tight italic sm:text-5xl">Case files</h1>
        <p className="text-muted-foreground">
          Every investigation Argus has made, newest first. Open one to see what Argus found,
          what it did and who decided.
        </p>
      </header>

      {error && (
        <p role="alert" className="rounded-2xl border border-foreground/20 bg-card p-4 text-sm">
          The case files could not be read: {error}.
        </p>
      )}

      {loading && data === null ? (
        <p role="status" className="text-muted-foreground">
          Reading the case files…
        </p>
      ) : incidents.length === 0 ? (
        !error && (
          <p className="text-muted-foreground">
            No case files yet. When an alert reaches Argus, its investigation is written up here.
          </p>
        )
      ) : (
        <section aria-label="Case files" className="rounded-2xl border border-border bg-card p-2">
          <CaseFileList incidents={incidents} />
          {incidents.length === CASE_FILES_LIMIT && (
            <p className="px-3 py-3 text-sm text-faint">
              The newest {CASE_FILES_LIMIT} are shown.
            </p>
          )}
        </section>
      )}
    </div>
  );
}
