import { render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as client from "../../api/client";
import { App } from "../../App";
import { IncidentsProvider } from "../../state/IncidentsProvider";
import { makeApp, makeGraveyard, makeHealthyApp, makeIncident } from "../../test/fixtures";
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

    expect(await screen.findByText("1 app needs you.")).toBeVisible();
    const counts = Object.fromEntries(
      screen
        .getAllByRole("term")
        .map((term) => [term.textContent, term.nextElementSibling?.textContent]),
    );
    expect(counts).toEqual({ Apps: "4", "Need you": "1", "Argus at work": "1", Broken: "1" });
    expect(screen.getAllByRole("article")).toHaveLength(4);
  });

  it("says when Argus is at work and nothing needs you", async () => {
    listApps.mockResolvedValue(makeGraveyard([working, makeHealthyApp()]));
    await renderAt("/dashboard");
    expect(await screen.findByText("Argus is working on 1 app. Nothing needs you.")).toBeVisible();
  });

  it("says when apps are broken and no alert has reached Argus", async () => {
    listApps.mockResolvedValue(makeGraveyard([crashing, { ...crashing, name: "other" }]));
    await renderAt("/dashboard");
    expect(
      await screen.findByText("2 apps are broken. No alert about them has reached Argus yet."),
    ).toBeVisible();
  });

  it("says when all is quiet", async () => {
    listApps.mockResolvedValue(makeGraveyard([makeHealthyApp()]));
    await renderAt("/dashboard");
    expect(await screen.findByText("All quiet: every app is healthy.")).toBeVisible();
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
    const legend = await screen.findByRole("region", { name: "What the graves say" });
    for (const look of Object.values(GRAVE_LOOK)) {
      expect(within(legend).getByText(look.words)).toBeVisible();
    }
  });

  it("lists the latest six case files, with a link to all of them", async () => {
    listIncidents.mockResolvedValue(
      Array.from({ length: 8 }, (_, index) => makeIncident({ id: `inc-${index}` })),
    );
    await renderAt("/dashboard");

    const latest = await screen.findByRole("region", { name: "Latest case files" });
    await waitFor(() => expect(within(latest).getAllByRole("link")).toHaveLength(7));
    expect(within(latest).getByRole("link", { name: /all case files/i })).toHaveAttribute(
      "href",
      "/incidents",
    );
    expect(
      within(latest).getAllByRole("link", { name: /memory-zombie/ })[0],
    ).toHaveAttribute("href", "/incidents/inc-0");
  });

  it("shows the run mode in words", async () => {
    await renderAt("/dashboard");
    expect(await screen.findByText("Live")).toHaveTextContent("Live: fixes are applied");
  });

  it("puts what needs you in the tab's title, like an unread count", async () => {
    listApps.mockResolvedValue(makeGraveyard([makeApp(), makeHealthyApp()]));
    await renderAt("/dashboard");
    await waitFor(() => expect(document.title).toBe("(1) The graveyard · Argus Agent"));
  });
});

describe("the case files page", () => {
  it("asks for the newest 200 and lists them", async () => {
    listIncidents.mockResolvedValue([
      makeIncident({ id: "inc-a", status: "resolved" }),
      makeIncident({ id: "inc-b", status: "escalated", deploymentName: "crash-wraith" }),
    ]);
    await renderAt("/incidents");

    expect(await screen.findByRole("heading", { level: 1, name: "Case files" })).toBeVisible();
    await waitFor(() => expect(listIncidents).toHaveBeenCalledWith(200));
    const list = await screen.findByRole("region", { name: "Case files" });
    expect(within(list).getByRole("link", { name: /crash-wraith/ })).toHaveAttribute(
      "href",
      "/incidents/inc-b",
    );
    expect(within(list).getByText(/needs a human/i)).toBeVisible();
  });

  it("says so when there are none yet", async () => {
    await renderAt("/incidents");
    expect(await screen.findByText(/no case files yet/i)).toBeVisible();
  });
});
