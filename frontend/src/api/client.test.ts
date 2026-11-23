import { beforeEach, describe, expect, it, vi } from "vitest";

import { makeIncident } from "../test/fixtures";
import type { AgentEvent } from "../types/incident";
import {
  ApiError,
  getApproverName,
  getIncidentEvents,
  listApps,
  listIncidents,
  openEventStream,
  postDecision,
  summonIncident,
} from "./client";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

function lastCall(): { url: string; init: RequestInit } {
  const call = fetchMock.mock.calls.at(-1);
  if (!call) {
    throw new Error("fetch was not called");
  }
  return { url: String(call[0]), init: call[1] ?? {} };
}

describe("REST calls", () => {
  it("lists the newest 50 incidents unless asked for more", async () => {
    fetchMock.mockImplementation(() => Promise.resolve(jsonResponse([makeIncident()])));

    const incidents = await listIncidents();
    expect(lastCall().url).toBe("/api/v1/incidents?limit=50");
    expect(incidents[0]?.id).toBe("inc-1");

    await listIncidents(200);
    expect(lastCall().url).toBe("/api/v1/incidents?limit=200");
  });

  it("reads the graveyard from /api/v1/apps", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({ apps: [], problems: [], checkedAt: "2026-11-23T12:00:00Z" }),
    );

    const graveyard = await listApps();

    expect(lastCall().url).toBe("/api/v1/apps");
    expect(graveyard.problems).toEqual([]);
  });

  it("requests the event timeline of one incident", async () => {
    fetchMock.mockResolvedValue(jsonResponse([]));
    await getIncidentEvents("inc 1");
    expect(lastCall().url).toBe("/api/v1/incidents/inc%201/events");
  });

  it("summons a test incident with the chosen scenario", async () => {
    fetchMock.mockResolvedValue(jsonResponse(makeIncident(), 201));

    await summonIncident("oom");

    const { url, init } = lastCall();
    expect(url).toBe("/api/v1/incidents");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ scenario: "oom" });
  });

  it("posts an approval with the approver and a trimmed reason", async () => {
    fetchMock.mockResolvedValue(jsonResponse(makeIncident()));

    await postDecision("inc-1", true, "  Ada  ", "  looks safe  ");

    const { url, init } = lastCall();
    expect(url).toBe("/api/v1/incidents/inc-1/decision");
    expect(JSON.parse(String(init.body))).toEqual({
      approved: true,
      approver: "Ada",
      reason: "looks safe",
    });
  });

  it("leaves the reason out when it is empty", async () => {
    fetchMock.mockResolvedValue(jsonResponse(makeIncident()));
    await postDecision("inc-1", false, "Ada", "   ");
    expect(JSON.parse(String(lastCall().init.body))).toEqual({ approved: false, approver: "Ada" });
  });

  it("offers the approver's name again after a decision, in this session only", async () => {
    window.sessionStorage.clear();
    expect(getApproverName()).toBe("");

    fetchMock.mockResolvedValue(jsonResponse({ detail: "Cannot record a decision." }, 409));
    await postDecision("inc-1", true, "Grace").catch(() => undefined);
    expect(getApproverName()).toBe("");

    fetchMock.mockResolvedValue(jsonResponse(makeIncident()));
    await postDecision("inc-1", true, " Ada ");
    expect(getApproverName()).toBe("Ada");
  });

  it("throws ApiError with the status and the backend's detail", async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: "Cannot record a decision." }, 409));

    const failure = await postDecision("inc-1", true, "Ada").catch((cause: unknown) => cause);

    expect(failure).toBeInstanceOf(ApiError);
    expect((failure as ApiError).status).toBe(409);
    expect((failure as ApiError).message).toBe("Cannot record a decision.");
  });

  it("falls back to the status when the error body is not JSON", async () => {
    fetchMock.mockResolvedValue(new Response("boom", { status: 500, statusText: "Server Error" }));

    const failure = await listIncidents().catch((cause: unknown) => cause);

    expect((failure as ApiError).status).toBe(500);
    expect((failure as ApiError).message).toBe("Server Error");
  });
});

class FakeEventSource {
  static instances: FakeEventSource[] = [];
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onmessage: ((message: MessageEvent<string>) => void) | null = null;
  readonly close = vi.fn();
  readonly url: string;

  constructor(url: string) {
    this.url = url;
    FakeEventSource.instances.push(this);
  }

  emit(data: string) {
    this.onmessage?.({ data } as MessageEvent<string>);
  }
}

describe("openEventStream", () => {
  beforeEach(() => {
    FakeEventSource.instances = [];
    vi.stubGlobal("EventSource", FakeEventSource);
  });

  it("delivers agent events that arrive as unnamed messages", () => {
    const received: AgentEvent[] = [];
    openEventStream({ onEvent: (event) => received.push(event) });
    const source = FakeEventSource.instances[0]!;

    source.emit(JSON.stringify({ type: "node_entered", incident_id: "inc-1", payload: {} }));

    expect(source.url).toBe("/api/v1/stream");
    expect(received).toEqual([{ type: "node_entered", incident_id: "inc-1", payload: {} }]);
  });

  it("ignores messages that are not agent events", () => {
    const onEvent = vi.fn();
    openEventStream({ onEvent });
    const source = FakeEventSource.instances[0]!;

    source.emit("not json");
    source.emit(JSON.stringify({ status: "connected" }));
    source.emit(JSON.stringify(null));

    expect(onEvent).not.toHaveBeenCalled();
  });

  it("reports open and error, and closes the stream on request", () => {
    const onOpen = vi.fn();
    const onError = vi.fn();
    const close = openEventStream({ onEvent: vi.fn(), onOpen, onError });
    const source = FakeEventSource.instances[0]!;

    source.onopen?.();
    source.onerror?.();
    close();

    expect(onOpen).toHaveBeenCalledOnce();
    expect(onError).toHaveBeenCalledOnce();
    expect(source.close).toHaveBeenCalledOnce();
  });
});
