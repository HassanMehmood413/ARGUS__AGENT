/**
 * Live incident state for the whole dashboard.
 *
 * Order matters (spec R8.7): the list is fetched first, and only then is the
 * event stream opened, so an incident created before the browser connected is
 * never missed. After that events trigger a re-fetch (R8.8), one per burst
 * (spec phase-5-haunted-ui R5.4); the backend updates an incident before it
 * publishes the event about it, so the re-fetch returns the state the events
 * describe. The list is bounded: the newest 50 incidents.
 */

import {
  createContext,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import { getHealth, listIncidents, openEventStream } from "../api/client";
import type { AgentEvent, Health, Incident } from "../types/incident";

/**
 * How long the first event of a burst waits before the data is read again. The
 * events that arrive meanwhile ride along: the one read sees all of them.
 */
export const EVENT_COALESCE_MS = 250;

export interface IncidentsContextValue {
  incidents: Incident[];
  /** True until the first list request has finished. */
  loading: boolean;
  /** Message of the last failed list request, or null. */
  error: string | null;
  /** Whether the live event stream is connected. */
  connected: boolean;
  /** Incident Argus is working on right now, if any. */
  investigatingId: string | null;
  /** Incident whose approval dialog is open, if any. */
  approvalId: string | null;
  /** Most recent event, for views that react to events of one incident. */
  lastEvent: AgentEvent | null;
  health: Health | null;
  refresh: () => Promise<void>;
  openApproval: (incidentId: string) => void;
  closeApproval: () => void;
}

const IncidentsContext = createContext<IncidentsContextValue | null>(null);

export function useIncidents(): IncidentsContextValue {
  const value = useContext(IncidentsContext);
  if (value === null) {
    throw new Error("useIncidents must be used inside <IncidentsProvider>");
  }
  return value;
}

export function IncidentsProvider({ children }: { children: ReactNode }) {
  const [incidents, setIncidents] = useState<Incident[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [connected, setConnected] = useState(false);
  const [investigatingId, setInvestigatingId] = useState<string | null>(null);
  const [approvalId, setApprovalId] = useState<string | null>(null);
  const [lastEvent, setLastEvent] = useState<AgentEvent | null>(null);
  const [health, setHealth] = useState<Health | null>(null);

  // Events can arrive in bursts. Only the newest list response is applied, so
  // a slow earlier response can never overwrite a newer one.
  const latestRequest = useRef(0);

  const refresh = useCallback(async () => {
    const requestId = ++latestRequest.current;
    try {
      const next = await listIncidents();
      if (requestId === latestRequest.current) {
        setIncidents(next);
        setError(null);
      }
    } catch (cause) {
      if (requestId === latestRequest.current) {
        setError(cause instanceof Error ? cause.message : "Could not load incidents");
      }
    } finally {
      if (requestId === latestRequest.current) {
        setLoading(false);
      }
    }
  }, []);

  const refreshTimer = useRef<number | null>(null);

  const scheduleRefresh = useCallback(() => {
    if (refreshTimer.current !== null) {
      return; // A refresh is already on its way; it will see this event too.
    }
    refreshTimer.current = window.setTimeout(() => {
      refreshTimer.current = null;
      void refresh();
    }, EVENT_COALESCE_MS);
  }, [refresh]);

  useEffect(
    () => () => {
      if (refreshTimer.current !== null) {
        window.clearTimeout(refreshTimer.current);
        refreshTimer.current = null;
      }
    },
    [],
  );

  const handleEvent = useCallback(
    (event: AgentEvent) => {
      const id = event.incident_id;
      switch (event.type) {
        case "node_entered":
        case "fix_started":
        case "verification_started":
          setInvestigatingId(id);
          break;
        case "awaiting_approval":
          setInvestigatingId((current) => (current === id ? null : current));
          setApprovalId(id);
          break;
        case "report_written":
        case "error":
          setInvestigatingId((current) => (current === id ? null : current));
          setApprovalId((current) => (current === id ? null : current));
          break;
        default:
          break;
      }
      setLastEvent(event);
      scheduleRefresh();
    },
    [scheduleRefresh],
  );

  useEffect(() => {
    let cancelled = false;
    let closeStream: (() => void) | null = null;
    let droppedOnce = false;

    void getHealth()
      .then((value) => {
        if (!cancelled) {
          setHealth(value);
        }
      })
      .catch(() => {
        // The banner is optional; the list request reports connection problems.
      });

    void refresh().then(() => {
      if (cancelled) {
        return;
      }
      closeStream = openEventStream({
        onEvent: handleEvent,
        onOpen: () => {
          setConnected(true);
          if (droppedOnce) {
            // Events sent while the stream was down are gone; catch up.
            void refresh();
          }
        },
        onError: () => {
          droppedOnce = true;
          setConnected(false);
        },
      });
    });

    return () => {
      cancelled = true;
      closeStream?.();
    };
  }, [refresh, handleEvent]);

  const openApproval = useCallback((incidentId: string) => setApprovalId(incidentId), []);
  const closeApproval = useCallback(() => setApprovalId(null), []);

  const value = useMemo<IncidentsContextValue>(
    () => ({
      incidents,
      loading,
      error,
      connected,
      investigatingId,
      approvalId,
      lastEvent,
      health,
      refresh,
      openApproval,
      closeApproval,
    }),
    [
      incidents,
      loading,
      error,
      connected,
      investigatingId,
      approvalId,
      lastEvent,
      health,
      refresh,
      openApproval,
      closeApproval,
    ],
  );

  return <IncidentsContext.Provider value={value}>{children}</IncidentsContext.Provider>;
}
