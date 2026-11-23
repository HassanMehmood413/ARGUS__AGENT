import { listApps } from "../api/client";
import type { AppsResponse } from "../types/apps";
import { type LiveResource, useLiveResource } from "./useLiveResource";

/** The graveyard is read every 10 seconds while it is on screen (spec R5.4). */
export const APPS_POLL_MS = 10_000;

/** Every app of every watched namespace, with its grave, kept fresh. */
export function useApps(): LiveResource<AppsResponse> {
  return useLiveResource(listApps, APPS_POLL_MS);
}
