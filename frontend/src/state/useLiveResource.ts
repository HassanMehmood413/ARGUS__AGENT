import { useCallback, useEffect, useRef, useState } from "react";

import { EVENT_COALESCE_MS, useIncidents } from "./IncidentsProvider";

export interface LiveResource<T> {
  data: T | null;
  /** Message of the last failed read, or null. The last good data stays shown. */
  error: string | null;
  /** True until the first read has finished. */
  loading: boolean;
  reload: () => void;
}

function isVisible(): boolean {
  return document.visibilityState !== "hidden";
}

/**
 * Data that follows the cluster (spec phase-5-haunted-ui R5.4). It is read when
 * the page opens, again soon after agent events (one read per burst), and with
 * `pollMs` on an interval, but only while the page is visible: a hidden tab
 * costs the backend nothing, and catches up the moment it is shown again.
 *
 * `load` must keep its identity between renders (a module-level function).
 */
export function useLiveResource<T>(load: () => Promise<T>, pollMs?: number): LiveResource<T> {
  const { lastEvent } = useIncidents();
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  // Only the newest read is applied, so a slow earlier answer never wins.
  const latest = useRef(0);
  const mounted = useRef(false);

  const reload = useCallback(() => {
    const id = ++latest.current;
    load().then(
      (value) => {
        if (mounted.current && id === latest.current) {
          setData(value);
          setError(null);
          setLoading(false);
        }
      },
      (cause: unknown) => {
        if (mounted.current && id === latest.current) {
          setError(cause instanceof Error ? cause.message : "Could not be read");
          setLoading(false);
        }
      },
    );
  }, [load]);

  // Read now; then, if asked, every pollMs while the page is visible.
  useEffect(() => {
    mounted.current = true;
    reload();
    let timer: number | undefined;
    const start = () => {
      if (pollMs && timer === undefined) {
        timer = window.setInterval(reload, pollMs);
      }
    };
    const stop = () => {
      if (timer !== undefined) {
        window.clearInterval(timer);
        timer = undefined;
      }
    };
    const onVisibility = () => {
      if (isVisible()) {
        reload();
        start();
      } else {
        stop();
      }
    };
    if (isVisible()) {
      start();
    }
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      mounted.current = false;
      stop();
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [reload, pollMs]);

  // One read per burst of agent events. The event that was current when the
  // page opened is not news: the first read already saw it.
  const seenAtOpen = useRef(lastEvent);
  const pending = useRef<number | null>(null);
  useEffect(() => {
    if (lastEvent === null || lastEvent === seenAtOpen.current || pending.current !== null) {
      return;
    }
    if (!isVisible()) {
      return; // Read when the page is shown again.
    }
    pending.current = window.setTimeout(() => {
      pending.current = null;
      reload();
    }, EVENT_COALESCE_MS);
  }, [lastEvent, reload]);

  useEffect(
    () => () => {
      if (pending.current !== null) {
        window.clearTimeout(pending.current);
        pending.current = null;
      }
    },
    [],
  );

  return { data, error, loading, reload };
}
