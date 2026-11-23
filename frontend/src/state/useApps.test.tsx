import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as client from "../api/client";
import type { EventStreamHandlers } from "../api/client";
import { makeApp, makeGraveyard } from "../test/fixtures";
import { EVENT_COALESCE_MS, IncidentsProvider } from "./IncidentsProvider";
import { APPS_POLL_MS, useApps } from "./useApps";

vi.mock("../api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api/client")>();
  return {
    ...actual,
    listIncidents: vi.fn(),
    listApps: vi.fn(),
    getHealth: vi.fn(),
    openEventStream: vi.fn(),
  };
});

const listApps = vi.mocked(client.listApps);
let stream: EventStreamHandlers | null = null;
let visibility: DocumentVisibilityState = "visible";

function setVisibility(value: DocumentVisibilityState) {
  visibility = value;
  act(() => {
    document.dispatchEvent(new Event("visibilitychange"));
  });
}

/** Let the pending promises (the reads and their answers) settle. */
async function settle() {
  await act(async () => {
    for (let index = 0; index < 5; index += 1) {
      await Promise.resolve();
    }
  });
}

async function advance(ms: number) {
  await act(async () => {
    vi.advanceTimersByTime(ms);
  });
  await settle();
}

function Probe() {
  const { data } = useApps();
  return <p>{data ? `${data.apps.length} apps` : "nothing yet"}</p>;
}

async function renderProbe() {
  render(
    <IncidentsProvider>
      <Probe />
    </IncidentsProvider>,
  );
  await settle();
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.clearAllMocks();
  stream = null;
  visibility = "visible";
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    get: () => visibility,
  });
  vi.mocked(client.listIncidents).mockResolvedValue([]);
  vi.mocked(client.getHealth).mockRejectedValue(new Error("not needed"));
  vi.mocked(client.openEventStream).mockImplementation((handlers) => {
    stream = handlers;
    return () => {};
  });
  listApps.mockResolvedValue(makeGraveyard([makeApp()]));
});

afterEach(() => {
  vi.useRealTimers();
  visibility = "visible";
});

describe("the graveyard stays fresh (spec R5.4)", () => {
  it("is read when the page opens and every 10 seconds after", async () => {
    await renderProbe();
    expect(screen.getByText("1 apps")).toBeInTheDocument();
    expect(listApps).toHaveBeenCalledTimes(1);

    await advance(APPS_POLL_MS);
    expect(listApps).toHaveBeenCalledTimes(2);

    await advance(APPS_POLL_MS);
    expect(listApps).toHaveBeenCalledTimes(3);
  });

  it("is not read while the page is hidden, and catches up when it is shown", async () => {
    await renderProbe();
    setVisibility("hidden");

    await advance(APPS_POLL_MS * 6);
    expect(listApps).toHaveBeenCalledTimes(1);

    setVisibility("visible");
    await settle();
    expect(listApps).toHaveBeenCalledTimes(2);

    await advance(APPS_POLL_MS);
    expect(listApps).toHaveBeenCalledTimes(3);
  });

  it("is read once for a burst of events", async () => {
    await renderProbe();
    expect(stream).not.toBeNull();

    act(() => {
      for (const type of ["node_entered", "fix_proposed", "fix_started", "fix_applied"] as const) {
        stream?.onEvent({ type, incident_id: "inc-1", payload: {} });
      }
    });
    await advance(EVENT_COALESCE_MS);

    expect(listApps).toHaveBeenCalledTimes(2);
    await advance(EVENT_COALESCE_MS * 4);
    expect(listApps).toHaveBeenCalledTimes(2);
  });

  it("is not read for events while the page is hidden", async () => {
    await renderProbe();
    setVisibility("hidden");

    act(() => {
      stream?.onEvent({ type: "fix_applied", incident_id: "inc-1", payload: {} });
    });
    await advance(EVENT_COALESCE_MS * 4);

    expect(listApps).toHaveBeenCalledTimes(1);
  });

  it("keeps the last good graveyard when a read fails", async () => {
    await renderProbe();
    listApps.mockRejectedValueOnce(new Error("Service Unavailable"));

    await advance(APPS_POLL_MS);

    expect(listApps).toHaveBeenCalledTimes(2);
    expect(screen.getByText("1 apps")).toBeInTheDocument();
  });
});
