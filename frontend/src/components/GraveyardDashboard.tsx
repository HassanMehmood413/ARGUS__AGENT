import { useIncidents } from "../state/IncidentsProvider";
import { GraveCard } from "./GraveCard";
import { SummonControl } from "./SummonControl";

/**
 * The main page: one grave per incident, newest first (spec R8.3), plus the
 * control to summon a test incident.
 */
export function GraveyardDashboard() {
  const { incidents, loading, error, investigatingId, openApproval, refresh } = useIncidents();

  return (
    <div className="flex flex-col gap-6">
      <SummonControl onSummoned={() => void refresh()} />

      <section aria-labelledby="incidents-heading" className="flex flex-col gap-3">
        <h2 id="incidents-heading" className="text-xl font-bold">
          Incidents
        </h2>

        {error && (
          <p role="alert" className="rounded border border-blood-moon p-3">
            Could not load incidents: {error}
          </p>
        )}

        {loading ? (
          <p role="status">Loading incidents…</p>
        ) : incidents.length === 0 && !error ? (
          <p>
            No incidents yet. The graveyard is quiet. Summon a test incident above to see Argus
            at work.
          </p>
        ) : (
          <ul className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
            {incidents.map((incident) => (
              <li key={incident.id}>
                <GraveCard
                  incident={incident}
                  investigating={incident.id === investigatingId}
                  onReview={openApproval}
                />
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
