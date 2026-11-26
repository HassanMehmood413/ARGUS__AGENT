import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as client from "../../api/client";
import { App } from "../../App";
import { IncidentsProvider } from "../../state/IncidentsProvider";
import { makeActionRecord, makeApp, makeGraveyard, makeHealthyApp, makeIncident } from "../../test/fixtures";
import { GRAVE_LOOK } from "./graveLook";

vi.mock("../../api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../api/client")>();
  return {
    ...actual,
    listIncidents: vi.fn(),
    listApps: vi.fn(),
    getHealth: vi.fn(),
    openEventStream: vi.fn(),
  };
});

const listIncidents = vi.mocked(client.listIncidents);
const listApps = vi.mocked(client.listApps);

async function renderAt(path: string) {
  render(
    <MemoryRouter initialEntries={[path]}>
      <IncidentsProvider>
        <App />
      </IncidentsProvider>
    </MemoryRouter>,
  );
  await waitFor(() => expect(client.openEventStream).toHaveBeenCalled());
}

beforeEach(() => {
  vi.clearAllMocks();
  listIncidents.mockResolvedValue([]);
  listApps.mockResolvedValue(makeGraveyard());
  vi.mocked(client.getHealth).mockResolvedValue({
    status: "ok",
    version: "0.1.0",
    dryRun: false,
    llmProvider: "openai",
    llmModel: "openai/gpt-4o-mini",
    kubernetesMode: "real",
    watchedNamespaces: ["crypt", "payments"],
    accessCodeRequired: false,
    demoMode: false,
    confidenceThreshold: 0.8,
    llmBudgetReached: false,
  });
  vi.mocked(client.openEventStream).mockReturnValue(() => {});
});

const crashing = makeApp({
  name: "crash-wraith",
  state: "crash_loop",
  detail: "Crashes on start: 42 restarts, exit code 1",
  incident: null,
});
const working = makeApp({
  name: "frozen-specter",
  state: "fixing",
  detail: "Applying the fix: restart it",
  incident: { ...makeApp().incident!, id: "inc-2", status: "fixing" },
});

describe("the graveyard (spec phase-5-haunted-ui R1)", () => {
  it("answers first whether anything needs you, then counts the rest", async () => {
    listApps.mockResolvedValue(
      makeGraveyard([crashing, makeApp(), working, makeHealthyApp()]),
    );
    await renderAt("/dashboard");

    expect(await screen.findByText("1 app needs your attention.")).toBeVisible();
    const counts = Object.fromEntries(
      screen
        .getAllByRole("term")
        .map((term) => [term.textContent, term.nextElementSibling?.textContent]),
    );
    expect(counts).toEqual({ Apps: "4", "Needs attention": "1", "In progress": "1", Unhealthy: "1" });
    expect(screen.getAllByRole("article")).toHaveLength(4);
  });

  it("says when Argus is at work", async () => {
    listApps.mockResolvedValue(makeGraveyard([working, makeHealthyApp()]));
    await renderAt("/dashboard");
    expect(await screen.findByText("Argus is working on 1 app.")).toBeVisible();
  });

  it("says when apps are unhealthy", async () => {
    listApps.mockResolvedValue(makeGraveyard([crashing, { ...crashing, name: "other" }]));
    await renderAt("/dashboard");
    expect(
      await screen.findByText("2 apps are unhealthy."),
    ).toBeVisible();
  });

  it("says when all is quiet", async () => {
    listApps.mockResolvedValue(makeGraveyard([makeHealthyApp()]));
    await renderAt("/dashboard");
    expect(await screen.findByText("No app needs attention.")).toBeVisible();
    expect(
      screen.queryByRole("region", { name: "Waiting for your approval" }),
    ).not.toBeInTheDocument();
  });

  it("groups the graves by namespace", async () => {
    listApps.mockResolvedValue(
      makeGraveyard([makeHealthyApp(), { ...makeHealthyApp("ledger"), namespace: "payments" }]),
    );
    await renderAt("/dashboard");

    const crypt = await screen.findByRole("region", { name: /crypt/ });
    const payments = screen.getByRole("region", { name: /payments/ });
    expect(within(crypt).getByRole("article", { name: "healthy-ghost" })).toBeVisible();
    expect(within(payments).getByRole("article", { name: "ledger" })).toBeVisible();
  });

  it("names a namespace Argus cannot read, with what to do", async () => {
    const message =
      "Argus may not read this namespace. Bind the argus-agent ClusterRole there with a RoleBinding (see deploy/argus-rbac.yaml).";
    listApps.mockResolvedValue(
      makeGraveyard([makeHealthyApp()], [{ namespace: "payments", message }]),
    );
    await renderAt("/dashboard");

    const problems = await screen.findByRole("region", { name: "A namespace Argus cannot read" });
    expect(problems).toHaveTextContent(`payments: ${message}`);
    expect(screen.getByRole("article", { name: "healthy-ghost" })).toBeVisible();
  });

  it("always shows the legend of every state", async () => {
    await renderAt("/dashboard");
    const legend = await screen.findByRole("region", { name: "Application status guide" });
    for (const look of Object.values(GRAVE_LOOK)) {
      expect(within(legend).getAllByText(look.words).some((item) => item.tagName === "SPAN")).toBe(true);
    }
  });

  it("lists the latest six case files, with a link to all of them", async () => {
    listIncidents.mockResolvedValue(
      Array.from({ length: 8 }, (_, index) => makeIncident({ id: `inc-${index}` })),
    );
    await renderAt("/dashboard");

    const latest = await screen.findByRole("region", { name: "Recent issues and fixes" });
    await waitFor(() => expect(within(latest).getAllByRole("link")).toHaveLength(7));
    expect(within(latest).getByRole("link", { name: /all issues and fixes/i })).toHaveAttribute(
      "href",
      "/incidents",
    );
    expect(
      within(latest).getAllByRole("link", { name: /memory-zombie/ })[0],
    ).toHaveAttribute("href", "/incidents/inc-0");
  });

  it("summarizes connected apps and updates the last 24 hours after a Telegram decision", async () => {
    const recentAt = new Date(Date.now() - 60_000).toISOString();
    const oldAt = new Date(Date.now() - 48 * 60 * 60 * 1000).toISOString();
    const waiting = makeIncident({ createdAt: recentAt, updatedAt: recentAt });
    const verified = makeIncident({
      id: "inc-2", deploymentName: "ledger", status: "resolved",
      createdAt: oldAt, updatedAt: recentAt,
      verification: { outcome: "healthy", seconds: 25, detail: "Ready" },
    });
    listApps.mockResolvedValue(makeGraveyard([makeHealthyApp("ledger"), makeApp()]));
    listIncidents.mockResolvedValue([waiting, verified]);
    await renderAt("/dashboard");

    const cluster = await screen.findByRole("region", { name: "Argus connected" });
    expect(cluster).toHaveTextContent("1 of 2 apps healthy");
    expect(cluster).toHaveTextContent("1 / 2 ready replicas");
    const activity = screen.getByRole("region", { name: "Recent issues and fixes" });
    expect(within(activity).getByText("Issues opened")).toHaveTextContent("1Issues opened");
    expect(within(activity).getByText("Fixes verified")).toHaveTextContent("1Fixes verified");
    expect(within(activity).getByRole("link", { name: /memory-zombie.*Waiting for approval/ }))
      .toContainHTML(`datetime="${recentAt}"`);

    const decided = { ...waiting, decision: "approved" as const, status: "fixing" as const,
      decidedAt: new Date().toISOString(), decidedBy: "Ada (Telegram)" };
    listIncidents.mockResolvedValue([decided, verified]);
    listApps.mockResolvedValue(makeGraveyard([makeHealthyApp("ledger"), working]));
    act(() => {
      vi.mocked(client.openEventStream).mock.calls[0]![0].onEvent({
        type: "decision_recorded", incident_id: waiting.id, payload: {},
      });
    });
    expect(await within(activity).findByText("Approved via Telegram")).toBeVisible();
    expect(within(activity).getByText("Telegram approvals")).toHaveTextContent("1Telegram approvals");
    expect(within(activity).getByRole("link", { name: /memory-zombie.*Applying the fix/ }))
      .toContainHTML(`datetime="${decided.decidedAt}"`);
    await waitFor(() => expect(screen.queryByRole("region", { name: "Waiting for your approval" })).toBeNull());
  });

  it("shows the run mode in words", async () => {
    await renderAt("/dashboard");
    expect(await screen.findByText("Live")).toHaveTextContent("Live: fixes are applied");
  });

  it("puts what needs you in the tab's title, like an unread count", async () => {
    listApps.mockResolvedValue(makeGraveyard([makeApp(), makeHealthyApp()]));
    await renderAt("/dashboard");
    await waitFor(() => expect(document.title).toBe("(1) Applications · Argus Agent"));
  });
});

describe("the case files page", () => {
  it("asks for the newest 200 and lists them", async () => {
    listIncidents.mockResolvedValue([
      makeIncident({ id: "inc-a", status: "resolved" }),
      makeIncident({ id: "inc-b", status: "escalated", deploymentName: "crash-wraith" }),
    ]);
    await renderAt("/incidents");

    expect(await screen.findByRole("heading", { level: 1, name: "Issues and fixes" })).toBeVisible();
    await waitFor(() => expect(listIncidents).toHaveBeenCalledWith(200));
    const list = await screen.findByRole("region", { name: "Incidents" });
    expect(within(list).getByRole("link", { name: /crash-wraith/ })).toHaveAttribute(
      "href",
      "/incidents/inc-b",
    );
    expect(within(list).getByText(/needs a human/i)).toBeVisible();
  });

  it("says so when there are none yet", async () => {
    await renderAt("/incidents");
    expect(await screen.findByText(/no incidents yet/i)).toBeVisible();
  });

  it("separates active issues and verified fixes from dry runs", async () => {
    listIncidents.mockResolvedValue([
      makeIncident({ id: "inc-a", status: "fixing", deploymentName: "active-app" }),
      makeIncident({ id: "inc-b", status: "escalated", deploymentName: "needs-help" }),
      makeIncident({
        id: "inc-c",
        status: "resolved",
        deploymentName: "recovered-app",
        actions: [makeActionRecord()],
        verification: { outcome: "healthy", seconds: 10, detail: "Ready" },
      }),
      makeIncident({
        id: "inc-d",
        status: "resolved",
        deploymentName: "dry-run-app",
        actions: [makeActionRecord({ status: "dry_run" })],
      }),
    ]);
    await renderAt("/incidents");
    const list = await screen.findByRole("region", { name: "Incidents" });
    expect(within(list).getByText(/Dry run complete/i)).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "Active issues" }));
    expect(within(list).getAllByRole("link")).toHaveLength(2);
    expect(within(list).getByRole("link", { name: /active-app/ })).toBeVisible();
    expect(within(list).getByRole("link", { name: /needs-help/ })).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "Verified fixes" }));
    expect(within(list).getAllByRole("link")).toHaveLength(1);
    expect(within(list).getByRole("link", { name: /recovered-app.*fix verified/i })).toBeVisible();
  });
});
