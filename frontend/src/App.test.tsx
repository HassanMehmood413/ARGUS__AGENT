import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as client from "./api/client";
import type { EventStreamHandlers } from "./api/client";
import { App } from "./App";
import { IncidentsProvider } from "./state/IncidentsProvider";
import {
  makeActionRecord,
  makeApp,
  makeEvent,
  makeGraveyard,
  makeHealthyApp,
  makeIncident,
} from "./test/fixtures";
import type { AppGrave } from "./types/apps";
import type { AgentEvent, Incident } from "./types/incident";

vi.mock("./api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api/client")>();
  return {
    ...actual,
    listIncidents: vi.fn(),
    listApps: vi.fn(),
    getIncident: vi.fn(),
    getIncidentEvents: vi.fn(),
    getHealth: vi.fn(),
    summonIncident: vi.fn(),
    postDecision: vi.fn(),
    openEventStream: vi.fn(),
  };
});

const listIncidents = vi.mocked(client.listIncidents);
const listApps = vi.mocked(client.listApps);
const getIncident = vi.mocked(client.getIncident);
const getIncidentEvents = vi.mocked(client.getIncidentEvents);
const getHealth = vi.mocked(client.getHealth);
const postDecision = vi.mocked(client.postDecision);
const openEventStream = vi.mocked(client.openEventStream);

const closeStream = vi.fn();
let stream: EventStreamHandlers | null = null;
let callOrder: string[] = [];

function serverHas(...incidents: Incident[]) {
  listIncidents.mockImplementation(() => {
    callOrder.push("list");
    return Promise.resolve(incidents);
  });
}

function graveyardHas(...apps: AppGrave[]) {
  listApps.mockResolvedValue(makeGraveyard(apps));
}

async function renderApp(path = "/dashboard") {
  const view = render(
    <MemoryRouter initialEntries={[path]}>
      <IncidentsProvider>
        <App />
      </IncidentsProvider>
    </MemoryRouter>,
  );
  await waitFor(() => expect(openEventStream).toHaveBeenCalled());
  return view;
}

async function emit(event: AgentEvent) {
  await act(async () => {
    stream?.onEvent(event);
    await Promise.resolve();
  });
}

function agentEvent(type: AgentEvent["type"], incidentId = "inc-1"): AgentEvent {
  return { type, incident_id: incidentId, payload: {} };
}

beforeEach(() => {
  vi.clearAllMocks();
  stream = null;
  callOrder = [];
  serverHas();
  graveyardHas();
  getHealth.mockResolvedValue({
    status: "ok",
    version: "0.1.0",
    dryRun: true,
    llmProvider: "fake",
    llmModel: null,
    kubernetesMode: "fake",
    watchedNamespaces: ["crypt"],
    accessCodeRequired: false,
    demoMode: false,
    confidenceThreshold: 0.8,
    llmBudgetReached: false,
  });
  getIncidentEvents.mockResolvedValue([]);
  openEventStream.mockImplementation((handlers) => {
    callOrder.push("stream");
    stream = handlers;
    return closeStream;
  });
});

describe("loading and live updates", () => {
  it("fetches the incident list before it opens the event stream", async () => {
    await renderApp();
    expect(callOrder.slice(0, 2)).toEqual(["list", "stream"]);
  });

  it("shows an empty graveyard, the run mode and the watched namespaces", async () => {
    await renderApp();

    expect(await screen.findByText("No apps to watch yet.")).toBeVisible();
    expect(screen.getByText(/no apps here yet/i)).toBeVisible();
    expect(screen.getByText("Dry run")).toHaveTextContent("Dry run: nothing is changed");
    expect(
      await screen.findByText(
        "Watching crypt, built-in demo apps. Diagnosis by the built-in rules: no LLM is called.",
      ),
    ).toBeVisible();
  });

  it("reads the incidents and the graveyard once per burst of events", async () => {
    await renderApp();
    await waitFor(() => expect(listApps).toHaveBeenCalledOnce());
    const incidentsBefore = listIncidents.mock.calls.length;

    await emit(agentEvent("fix_proposed"));
    await emit(agentEvent("fix_started"));
    await emit(agentEvent("fix_applied"));

    await waitFor(() => expect(listIncidents.mock.calls.length).toBe(incidentsBefore + 1));
    await waitFor(() => expect(listApps).toHaveBeenCalledTimes(2));
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(listIncidents.mock.calls.length).toBe(incidentsBefore + 1);
    expect(listApps).toHaveBeenCalledTimes(2);
  });

  it("asks only for the newest incidents", async () => {
    await renderApp();
    expect(listIncidents).toHaveBeenCalledWith();
    expect(client.DASHBOARD_INCIDENTS).toBe(50);
  });

  it("shows Argus's eyes on the grave of an app Argus works on", async () => {
    graveyardHas(
      makeApp({ state: "investigating", detail: "Argus is reading the evidence" }),
      makeHealthyApp(),
    );
    await renderApp();

    const working = await screen.findByRole("article", { name: "memory-zombie" });
    expect(within(working).getByText("Investigating")).toBeVisible();
    expect(within(working).getByTestId("owl-eyes")).toBeInTheDocument();
    const calm = screen.getByRole("article", { name: "healthy-ghost" });
    expect(within(calm).queryByTestId("owl-eyes")).not.toBeInTheDocument();
  });

  it("reports the connection state and catches up after a dropped stream", async () => {
    await renderApp();
    expect(screen.getByText("Connecting…")).toBeVisible();

    act(() => stream?.onOpen?.());
    expect(screen.getByText("Connected")).toBeVisible();
    const before = listIncidents.mock.calls.length;

    act(() => stream?.onError?.());
    expect(screen.getByText("Reconnecting…")).toBeVisible();
    await act(async () => {
      stream?.onOpen?.();
      await Promise.resolve();
    });

    expect(listIncidents.mock.calls.length).toBe(before + 1);
  });

  it("shows an error when the incidents cannot be read", async () => {
    listIncidents.mockRejectedValue(new Error("Backend unreachable"));
    await renderApp();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The case files could not be read: Backend unreachable.",
    );
    expect(screen.queryByText(/no case files yet/i)).not.toBeInTheDocument();
  });

  it("shows an error when the graveyard cannot be read", async () => {
    listApps.mockRejectedValue(new Error("Service Unavailable"));
    await renderApp();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The graveyard could not be read: Service Unavailable.",
    );
  });

  it("closes the event stream when the dashboard goes away", async () => {
    const view = await renderApp();
    view.unmount();
    expect(closeStream).toHaveBeenCalledOnce();
  });
});

describe("approval flow", () => {
  it("opens the approval dialog when an incident starts waiting for approval", async () => {
    serverHas(makeIncident());
    await renderApp();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    await emit(agentEvent("awaiting_approval"));

    expect(await screen.findByRole("dialog", { name: "Review the fix" })).toBeVisible();
  });

  it("sends the approval and closes the dialog", async () => {
    serverHas(makeIncident());
    graveyardHas(makeApp());
    postDecision.mockResolvedValue(makeIncident({ status: "investigating" }));
    await renderApp();

    const grave = await screen.findByRole("article", { name: "memory-zombie" });
    fireEvent.click(within(grave).getByRole("button", { name: "Review fix for memory-zombie" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Your name"), { target: { value: "Ada" } });
    fireEvent.click(within(dialog).getByRole("button", { name: /seal the ritual/i }));

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(postDecision).toHaveBeenCalledWith("inc-1", true, "Ada", "");
  });

  it("never swaps an open dialog for another incident's", async () => {
    // Two fixes wait at once. The person is deciding the first: a second request
    // must not replace what is in front of them, or they could approve the wrong fix.
    const second = makeIncident({
      id: "inc-2",
      podName: "cursed-release",
      deploymentName: "cursed-release",
      proposedAction: "rollback_deployment",
    });
    serverHas(makeIncident(), second);
    postDecision.mockResolvedValue(makeIncident({ status: "fixing" }));
    await renderApp();

    await emit(agentEvent("awaiting_approval", "inc-1"));
    const dialog = await screen.findByRole("dialog", { name: "Review the fix" });
    expect(dialog).toHaveAccessibleDescription("For memory-zombie in namespace crypt.");
    fireEvent.change(within(dialog).getByLabelText("Your name"), { target: { value: "Ada" } });

    await emit(agentEvent("awaiting_approval", "inc-2"));

    expect(screen.getByRole("dialog")).toHaveAccessibleDescription(
      "For memory-zombie in namespace crypt.",
    );
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: /seal the ritual/i }));
    await waitFor(() => expect(postDecision).toHaveBeenCalledWith("inc-1", true, "Ada", ""));
  });

  it("starts each incident's dialog empty of the last one's reason", async () => {
    const second = makeIncident({
      id: "inc-2",
      podName: "cursed-release",
      deploymentName: "cursed-release",
    });
    serverHas(makeIncident(), second);
    await renderApp();

    await emit(agentEvent("awaiting_approval", "inc-1"));
    let dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText(/reason/i), { target: { value: "for inc-1" } });
    fireEvent.click(within(dialog).getByRole("button", { name: /decide later/i }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    await emit(agentEvent("awaiting_approval", "inc-2"));
    dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveAccessibleDescription("For cursed-release in namespace crypt.");
    expect(within(dialog).getByLabelText(/reason/i)).toHaveValue("");
  });

  it("closes the dialog when the report for that incident is written", async () => {
    serverHas(makeIncident());
    await renderApp();
    await emit(agentEvent("awaiting_approval"));
    expect(await screen.findByRole("dialog")).toBeVisible();

    serverHas(makeIncident({ status: "resolved", report: "# Incident Report" }));
    await emit(agentEvent("report_written"));

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("does not open a dialog for an incident that no longer waits for approval", async () => {
    serverHas(makeIncident({ status: "resolved" }));
    await renderApp();
    await screen.findByRole("link", { name: /memory-zombie/ });

    await emit(agentEvent("awaiting_approval"));

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("reads an incident that is not in the list before it opens its dialog", async () => {
    serverHas();
    getIncident.mockResolvedValue(makeIncident({ id: "inc-old" }));
    await renderApp();

    await emit(agentEvent("awaiting_approval", "inc-old"));

    expect(await screen.findByRole("dialog", { name: "Review the fix" })).toBeVisible();
    expect(getIncident).toHaveBeenCalledWith("inc-old");
  });

  it("offers the review on the approval strip as well", async () => {
    serverHas(makeIncident());
    graveyardHas(makeApp(), makeHealthyApp());
    await renderApp();

    const strip = await screen.findByRole("region", { name: "Waiting for your approval" });
    expect(strip).toHaveTextContent(
      "memory-zombie: Wants to raise its memory limit (medium risk)",
    );
    fireEvent.click(within(strip).getByRole("button", { name: "Review fix for memory-zombie" }));

    expect(await screen.findByRole("dialog", { name: "Review the fix" })).toBeVisible();
  });
});

describe("incident case file", () => {
  it("shows diagnosis, evidence, timeline and report", async () => {
    const incident = makeIncident({
      status: "resolved",
      report: "# Incident Report\n\nFinal status: resolved",
    });
    serverHas(incident);
    getIncident.mockResolvedValue(incident);
    getIncidentEvents.mockResolvedValue([
      makeEvent({ id: 1 }),
      makeEvent({
        id: 2,
        type: "analysis_complete",
        payload: { root_cause: "memory limit exceeded" },
      }),
      makeEvent({
        id: 3,
        type: "llm_called",
        payload: { attempt: 1, model: "openai/gpt-4o-mini", outcome: "timeout", duration_ms: 30000 },
      }),
      makeEvent({ id: 4, type: "report_written", payload: { status: "resolved" } }),
    ]);

    await renderApp("/incidents/inc-1");

    expect(await screen.findByRole("heading", { name: "memory-zombie" })).toBeVisible();
    expect(screen.getByText(/killed by the kernel/)).toBeVisible();
    expect(screen.getByText("last termination reason: OOMKilled")).toBeVisible();
    expect(screen.getByText("memory-zombie-6b474476c4-m7xqz")).toBeVisible();
    expect(screen.getByText(/Loading catalogue into memory/)).toBeVisible();
    expect(await screen.findByText(/Investigation started/)).toBeVisible();
    expect(screen.getByText(/Diagnosis: memory limit exceeded/)).toBeVisible();
    expect(screen.getByText(/Report written \(status: resolved\)/)).toBeVisible();
    expect(
      screen.getByText(/LLM call 1 to openai\/gpt-4o-mini: failed \(timeout\) in 30000 ms/),
    ).toBeVisible();
    expect(screen.getByText(/Final status: resolved/)).toBeVisible();
    expect(screen.getByText(/Handled in 4\.0 s/)).toBeVisible();
  });

  it("shows the deployment, its revisions, metrics and the exit code", async () => {
    const incident = makeIncident();
    serverHas(incident);
    getIncident.mockResolvedValue(incident);

    await renderApp("/incidents/inc-1");
    await screen.findByRole("heading", { name: "memory-zombie" });

    expect(screen.getByText("OOMKilled (exit code 137)")).toBeVisible();
    expect(screen.getByText("0 of 1 replicas")).toBeVisible();
    expect(screen.getByText("app: 64Mi")).toBeVisible();
    expect(screen.getByRole("list", { name: "Revision history" })).toHaveTextContent(
      "Revision 1 (current): memory-zombie:1.0, 0 of 1 ready",
    );
    expect(screen.getByText("61 Mi of 64 Mi (95%)")).toBeVisible();
    expect(screen.getByText("0.2 per minute")).toBeVisible();
  });

  it("says when the log is from the container run that crashed", async () => {
    const evidence = { ...makeIncident().evidence!, logSource: "previous" as const };
    const incident = makeIncident({ evidence });
    serverHas(incident);
    getIncident.mockResolvedValue(incident);

    await renderApp("/incidents/inc-1");

    expect(
      await screen.findByRole("heading", {
        name: "Log tail (from the container run that crashed)",
      }),
    ).toBeVisible();
  });

  it("shows an incident without deployment or metrics data", async () => {
    const evidence = { ...makeIncident().evidence!, deployment: null, metrics: null, logs: "" };
    const incident = makeIncident({ evidence });
    serverHas(incident);
    getIncident.mockResolvedValue(incident);

    await renderApp("/incidents/inc-1");
    await screen.findByRole("heading", { name: "memory-zombie" });

    expect(screen.queryByRole("heading", { name: "Deployment" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Metrics" })).toBeNull();
    expect(screen.getByText("(no log output)")).toBeVisible();
  });

  it("says where the data comes from", async () => {
    getHealth.mockResolvedValue({
      status: "ok",
      version: "0.1.0",
      dryRun: true,
      llmProvider: "openai",
      llmModel: "openai/gpt-4o-mini",
      kubernetesMode: "real",
      watchedNamespaces: ["crypt"],
      accessCodeRequired: false,
      demoMode: false,
      confidenceThreshold: 0.8,
      llmBudgetReached: false,
    });
    await renderApp();
    expect(
      await screen.findByText(
        "Watching crypt, read from the cluster. Diagnosis by openai/gpt-4o-mini.",
      ),
    ).toBeVisible();
  });

  it("says when no LLM is called", async () => {
    await renderApp();
    expect(
      await screen.findByText(
        "Watching crypt, built-in demo apps. Diagnosis by the built-in rules: no LLM is called.",
      ),
    ).toBeVisible();
  });

  it("explains why Argus did not act on an escalated incident", async () => {
    const reason = "crash-wraith exits by itself with code 1; a restart cannot help.";
    const incident = makeIncident({
      status: "escalated",
      proposedAction: null,
      risk: null,
      diagnosis: {
        ...makeIncident().diagnosis!,
        proposedActions: [],
        escalate: true,
        escalationReason: reason,
      },
    });
    serverHas(incident);
    getIncident.mockResolvedValue(incident);
    getIncidentEvents.mockResolvedValue([
      makeEvent({ id: 1, type: "escalated", payload: { reason } }),
    ]);

    await renderApp("/incidents/inc-1");

    const section = await screen.findByRole("heading", { name: "Why Argus did not act" });
    expect(section.parentElement).toHaveTextContent(reason);
    expect(section.parentElement).toHaveTextContent("Nothing was changed.");
    expect(screen.getAllByText("Needs a human")[0]).toBeVisible();
    expect(await screen.findByText(`Handed to a human: ${reason}`)).toBeVisible();
    expect(screen.queryByRole("button", { name: /review fix/i })).toBeNull();
  });

  it("lists what the guardrails changed", async () => {
    const note = "Dropped restart_deployment: Kubernetes is already restarting this container.";
    const incident = makeIncident({
      diagnosis: { ...makeIncident().diagnosis!, guardrailNotes: [note] },
    });
    serverHas(incident);
    getIncident.mockResolvedValue(incident);

    await renderApp("/incidents/inc-1");

    expect(await screen.findByRole("list", { name: "Guardrail notes" })).toHaveTextContent(note);
  });

  it("measures the confidence against the line under which Argus never acts alone", async () => {
    getHealth.mockResolvedValue({ ...(await getHealth()), confidenceThreshold: 0.9 });
    const incident = makeIncident({ confidence: 0.85 });
    serverHas(incident);
    getIncident.mockResolvedValue(incident);

    await renderApp("/incidents/inc-1");

    const found = await screen.findByRole("region", { name: "What Argus found" });
    await waitFor(() =>
      expect(within(found).getByRole("meter", { name: "Confidence" })).toHaveAttribute(
        "aria-valuetext",
        "85%, below the 90% line",
      ),
    );
    expect(within(found).getByText("Below 90%, Argus never fixes anything by itself.")).toBeVisible();
    expect(within(found).getByText(/built-in rules/)).toBeVisible();
  });

  it("asks for the decision at the top of the case file", async () => {
    const incident = makeIncident();
    serverHas(incident);
    getIncident.mockResolvedValue(incident);

    await renderApp("/incidents/inc-1");

    const ask = await screen.findByRole("region", { name: "Waiting for your approval" });
    expect(ask).toHaveTextContent("Argus wants to set memory limit.");
    expect(within(ask).getByText("Medium risk")).toBeVisible();
    fireEvent.click(within(ask).getByRole("button", { name: "Review fix" }));
    expect(await screen.findByRole("dialog", { name: "Review the fix" })).toBeVisible();
  });

  it("shows what Argus changed, field by field", async () => {
    const record = makeActionRecord();
    const incident = makeIncident({ status: "resolved", actions: [record] });
    serverHas(incident);
    getIncident.mockResolvedValue(incident);
    getIncidentEvents.mockResolvedValue([
      makeEvent({ id: 1, type: "fix_applied", payload: { results: [record] } }),
    ]);

    await renderApp("/incidents/inc-1");

    const heading = await screen.findByRole("heading", { name: "What Argus changed" });
    expect(heading.parentElement).toHaveTextContent("Set memory limit: Applied");
    expect(heading.parentElement).toHaveTextContent(record.message);
    const changes = screen.getByRole("table", { name: "Changes made by Set memory limit" });
    const rows = within(changes).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("container app memory limit64Mi128Mi");
    expect(await screen.findByText("The fix was applied")).toBeVisible();
  });

  it("says a dry run changed nothing", async () => {
    const record = makeActionRecord({
      status: "dry_run",
      message: "would set_memory_limit memory-zombie in crypt",
      before: null,
      after: null,
      changes: [],
    });
    const incident = makeIncident({ status: "resolved", actions: [record] });
    serverHas(incident);
    getIncident.mockResolvedValue(incident);
    getIncidentEvents.mockResolvedValue([
      makeEvent({ id: 1, type: "fix_applied", payload: { results: [record] } }),
    ]);

    await renderApp("/incidents/inc-1");

    const heading = await screen.findByRole("heading", { name: "What Argus changed" });
    expect(heading.parentElement).toHaveTextContent("Set memory limit: Dry run");
    expect(heading.parentElement).toHaveTextContent("Dry run: nothing was changed in the cluster.");
    expect(screen.queryByRole("table")).toBeNull();
    expect(
      await screen.findByText("Dry run: the fix was recorded, nothing was changed"),
    ).toBeVisible();
  });

  it("never says nothing was changed when a change may have been made", async () => {
    const message =
      "No answer to the Kubernetes write 'set_memory_limit'; the change may or may not have " +
      "been made. Check memory-zombie in crypt before changing it again.";
    const record = makeActionRecord({ status: "uncertain", message, after: null, changes: [] });
    const incident = makeIncident({
      status: "escalated",
      actions: [record],
      diagnosis: { ...makeIncident().diagnosis!, escalate: true, escalationReason: message },
    });
    serverHas(incident);
    getIncident.mockResolvedValue(incident);
    getIncidentEvents.mockResolvedValue([
      makeEvent({ id: 1, type: "fix_applied", payload: { results: [record] } }),
    ]);

    await renderApp("/incidents/inc-1");

    const why = await screen.findByRole("heading", { name: "Why Argus did not act" });
    expect(why.parentElement).toHaveTextContent("A change may or may not have been made");
    expect(why.parentElement).not.toHaveTextContent("Nothing was changed.");
    const changed = screen.getByRole("heading", { name: "What Argus changed" });
    expect(changed.parentElement).toHaveTextContent("Set memory limit: Outcome unknown");
    expect(await screen.findByText("The fix stopped: Outcome unknown")).toBeVisible();
  });

  it("shows who decided, and the decision and each action in the timeline", async () => {
    const record = makeActionRecord();
    const incident = makeIncident({
      status: "resolved",
      decision: "approved",
      decisionReason: "128Mi is fine",
      decidedBy: "Ada",
      decidedAt: "2026-11-22T08:00:02Z",
      actions: [record],
    });
    serverHas(incident);
    getIncident.mockResolvedValue(incident);
    getIncidentEvents.mockResolvedValue([
      makeEvent({
        id: 1,
        type: "decision_recorded",
        payload: { decision: "approved", approver: "Ada", reason: "128Mi is fine" },
      }),
      makeEvent({
        id: 2,
        type: "action_finished",
        payload: { name: "set_memory_limit", status: "applied", message: record.message },
      }),
    ]);

    await renderApp("/incidents/inc-1");

    const decided = await screen.findByText(
      (_, element) =>
        element?.tagName === "P" &&
        /^Approved by Ada on .+: 128Mi is fine$/.test(element.textContent ?? ""),
    );
    expect(decided).toBeVisible();
    expect(await screen.findByText("Approved by Ada: 128Mi is fine")).toBeVisible();
    expect(screen.getByText(`Set memory limit: Applied. ${record.message}`)).toBeVisible();
  });

  it("shows the notifications in the timeline", async () => {
    const incident = makeIncident();
    serverHas(incident);
    getIncident.mockResolvedValue(incident);
    getIncidentEvents.mockResolvedValue([
      makeEvent({ id: 1, type: "notification_sent", payload: { channel: "slack" } }),
      makeEvent({
        id: 2,
        type: "notification_failed",
        payload: { channel: "webhook", kind: "HTTP 500" },
      }),
      makeEvent({
        id: 3,
        type: "notification_sent",
        payload: { channel: "telegram", message_id: 42 },
      }),
    ]);

    await renderApp("/incidents/inc-1");

    expect(await screen.findByText("Notified Slack")).toBeVisible();
    expect(screen.getByText("Could not notify the webhook (HTTP 500)")).toBeVisible();
    expect(screen.getByText("Notified Telegram")).toBeVisible();
  });

  it("shows the verification and the steps of a live fix", async () => {
    const record = makeActionRecord();
    const incident = makeIncident({
      status: "resolved",
      actions: [record],
      verification: {
        outcome: "healthy",
        seconds: 25,
        detail: "1 of 1 replicas updated, 1 ready, 1 available; every pod running and ready",
      },
    });
    serverHas(incident);
    getIncident.mockResolvedValue(incident);
    getIncidentEvents.mockResolvedValue([
      makeEvent({ id: 1, type: "fix_started", payload: { actions: ["set_memory_limit"] } }),
      makeEvent({ id: 2, type: "verification_started", payload: { timeout_seconds: 120 } }),
      makeEvent({
        id: 3,
        type: "verification_finished",
        payload: { outcome: "healthy", seconds: 25, detail: "ok" },
      }),
    ]);

    await renderApp("/incidents/inc-1");

    const heading = await screen.findByRole("heading", { name: "Verification" });
    expect(heading.parentElement).toHaveTextContent(
      "The app recovered: healthy and stable 25 s after the fix.",
    );
    expect(heading.parentElement).toHaveTextContent("Last look: 1 of 1 replicas updated");
    expect(await screen.findByText("Applying the fix: set_memory_limit")).toBeVisible();
    expect(screen.getByText("Watching the app recover (up to 120 s)")).toBeVisible();
    expect(screen.getByText("The app is healthy again (checked for 25 s)")).toBeVisible();
  });

  it("says when the app did not recover after the fix", async () => {
    const incident = makeIncident({
      status: "escalated",
      actions: [makeActionRecord()],
      verification: { outcome: "not_recovered", seconds: 120, detail: "0 ready" },
    });
    serverHas(incident);
    getIncident.mockResolvedValue(incident);
    getIncidentEvents.mockResolvedValue([
      makeEvent({
        id: 1,
        type: "verification_finished",
        payload: { outcome: "not_recovered", seconds: 120, detail: "0 ready" },
      }),
    ]);

    await renderApp("/incidents/inc-1");

    const heading = await screen.findByRole("heading", { name: "Verification" });
    expect(heading.parentElement).toHaveTextContent(
      "The app did not recover within 120 s of the fix.",
    );
    const why = screen.getByRole("heading", { name: "Why Argus did not act" });
    expect(why.parentElement).toHaveTextContent("Argus changed the Deployment");
    expect(await screen.findByText("The app did not recover within 120 s")).toBeVisible();
  });

  it.each([
    ["fixing", "Applying the fix"],
    ["verifying", "Checking the fix"],
  ] as const)("shows an incident that is %s as still open", async (status, label) => {
    const incident = makeIncident({ status });
    serverHas(incident);
    getIncident.mockResolvedValue(incident);

    await renderApp("/incidents/inc-1");
    await screen.findByRole("heading", { name: "memory-zombie" });

    expect(screen.getAllByText(label)[0]).toBeVisible();
    expect(screen.queryByText(/Handled in/)).toBeNull();
    expect(screen.queryByRole("button", { name: /review fix/i })).toBeNull();
  });

  it("says why a fix waits for a human during the cooldown", async () => {
    const incident = makeIncident({ heldBack: {
      reason: "cooldown",
      fixedAt: "2026-11-23T10:42:00+00:00",
      incidentId: "inc-0",
      action: "restart_deployment",
      until: "2026-11-23T11:12:00+00:00",
      minutes: 30,
      note: "Not applied automatically: frozen-specter was fixed at 10:42 UTC (restart_deployment, incident inc-0); within 30 minutes of a fix a human decides.",
    } });
    serverHas(incident);
    getIncident.mockResolvedValue(incident);
    getIncidentEvents.mockResolvedValue([
      makeEvent({
        id: 1,
        type: "fix_proposed",
        payload: { held_back: "Not applied automatically: frozen-specter was fixed at 10:42 UTC (restart_deployment, incident inc-0); within 30 minutes of a fix a human decides." },
      }),
    ]);

    await renderApp("/incidents/inc-1");

    expect(await screen.findByText("Not applied automatically: frozen-specter was fixed at 10:42 UTC (restart_deployment, incident inc-0); within 30 minutes of a fix a human decides.")).toBeVisible();
    expect(await screen.findByText("A fix was proposed. Not applied automatically: frozen-specter was fixed at 10:42 UTC (restart_deployment, incident inc-0); within 30 minutes of a fix a human decides.")).toBeVisible();
  });

  it("does not show what Argus changed before a fix ran", async () => {
    const incident = makeIncident();
    serverHas(incident);
    getIncident.mockResolvedValue(incident);

    await renderApp("/incidents/inc-1");
    await screen.findByRole("heading", { name: "memory-zombie" });

    expect(screen.queryByRole("heading", { name: "What Argus changed" })).toBeNull();
  });

  it("does not show the escalation section for an incident Argus fixed", async () => {
    const incident = makeIncident({ status: "resolved" });
    serverHas(incident);
    getIncident.mockResolvedValue(incident);

    await renderApp("/incidents/inc-1");
    await screen.findByRole("heading", { name: "memory-zombie" });

    expect(screen.queryByRole("heading", { name: "Why Argus did not act" })).toBeNull();
  });

  it("reloads the timeline when an event about this incident arrives", async () => {
    const incident = makeIncident();
    serverHas(incident);
    getIncident.mockResolvedValue(incident);
    await renderApp("/incidents/inc-1");
    await screen.findByRole("heading", { name: "memory-zombie" });
    const before = getIncidentEvents.mock.calls.length;

    await emit(agentEvent("fix_applied", "another-incident"));
    expect(getIncidentEvents.mock.calls.length).toBe(before);

    await emit(agentEvent("fix_applied"));
    await waitFor(() => expect(getIncidentEvents.mock.calls.length).toBe(before + 1));
  });

  it("says so when the incident does not exist", async () => {
    getIncident.mockRejectedValue(new client.ApiError(404, "not found"));
    getIncidentEvents.mockRejectedValue(new client.ApiError(404, "not found"));

    await renderApp("/incidents/missing");

    expect(await screen.findByRole("alert")).toHaveTextContent("This incident does not exist.");
    // The incident list is at /dashboard since the landing page took / (phase-5-landing R1).
    expect(screen.getByRole("link", { name: /back to the graveyard/i })).toHaveAttribute(
      "href",
      "/dashboard",
    );
  });
});
