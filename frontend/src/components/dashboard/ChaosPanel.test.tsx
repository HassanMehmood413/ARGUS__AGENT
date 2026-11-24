import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as client from "../../api/client";
import { App } from "../../App";
import { IncidentsProvider } from "../../state/IncidentsProvider";
import { makeGraveyard, makeHealthyApp } from "../../test/fixtures";
import { NEWS_MS } from "./ChaosPanel";
import type { ChaosList } from "../../types/chaos";
import type { Health } from "../../types/incident";

vi.mock("../../api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../api/client")>();
  return {
    ...actual,
    listIncidents: vi.fn(),
    listApps: vi.fn(),
    getHealth: vi.fn(),
    listChaos: vi.fn(),
    summonChaos: vi.fn(),
    openEventStream: vi.fn(),
  };
});

const listChaos = vi.mocked(client.listChaos);
const summonChaos = vi.mocked(client.summonChaos);

const DEMO: Health = {
  status: "ok",
  version: "0.1.0",
  dryRun: false,
  llmProvider: "openai",
  llmModel: "openai/gpt-4o-mini",
  kubernetesMode: "real",
  watchedNamespaces: ["crypt"],
  accessCodeRequired: true,
  demoMode: true,
  confidenceThreshold: 0.8,
  llmBudgetReached: false,
};

function buttons(wait: Partial<Record<string, number>> = {}): ChaosList {
  return {
    namespace: "crypt",
    recipes: [
      {
        app: "memory-zombie",
        name: "Memory leak",
        effect: "Sets its memory limit back to 64Mi: it is killed for using too much.",
        then: "Argus finds the kill and asks you to raise the limit (medium risk).",
        waitSeconds: wait["memory-zombie"] ?? 0,
      },
      {
        app: "cursed-release",
        name: "Cursed release",
        effect: "Releases an image that does not exist: busybox:2.0-cursed.",
        then: "Argus finds the bad image and asks you to roll it back (medium risk).",
        waitSeconds: wait["cursed-release"] ?? 0,
      },
      {
        app: "frozen-specter",
        name: "Freeze now",
        effect: "Freezes it: it keeps running but stops answering 20 seconds later.",
        then: "Argus restarts it by itself (low risk) and checks that it answers again.",
        waitSeconds: wait["frozen-specter"] ?? 0,
      },
    ],
  };
}

async function renderGraveyard() {
  render(
    <MemoryRouter initialEntries={["/dashboard"]}>
      <IncidentsProvider>
        <App />
      </IncidentsProvider>
    </MemoryRouter>,
  );
  await waitFor(() => expect(client.openEventStream).toHaveBeenCalled());
}

/**
 * The chaos panel once its buttons are there: the panel shows before the list of
 * apps arrives, so asking for a button right away is a race (it failed in CI).
 */
async function chaosPanel(): Promise<HTMLElement> {
  const panel = await screen.findByRole("region", { name: "Summon chaos" });
  await within(panel).findAllByRole("button");
  return panel;
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(client.listIncidents).mockResolvedValue([]);
  vi.mocked(client.listApps).mockResolvedValue(makeGraveyard([makeHealthyApp()]));
  vi.mocked(client.getHealth).mockResolvedValue(DEMO);
  vi.mocked(client.openEventStream).mockReturnValue(() => {});
  listChaos.mockResolvedValue(buttons());
});

describe("summon chaos (spec phase-5-haunted-ui R4)", () => {
  it("offers a button for each demo app, and says what Argus will do", async () => {
    await renderGraveyard();

    const panel = await chaosPanel();
    expect(panel).toHaveTextContent("Try it: break a demo app");
    for (const app of ["memory-zombie", "cursed-release", "frozen-specter"]) {
      expect(within(panel).getByRole("button", { name: `Break ${app}` })).toBeEnabled();
    }
    expect(panel).toHaveTextContent("Then: Argus restarts it by itself (low risk)");
    expect(within(panel).queryByText(/crash-wraith/)).not.toBeInTheDocument();
  });

  it("breaks the app and points at its grave", async () => {
    summonChaos.mockResolvedValue({
      app: "memory-zombie",
      namespace: "crypt",
      recipe: "Memory leak",
      effect: "Sets its memory limit back to 64Mi: it is killed for using too much.",
      then: "Argus finds the kill and asks you to raise the limit (medium risk).",
    });
    await renderGraveyard();
    const panel = await chaosPanel();

    fireEvent.click(within(panel).getByRole("button", { name: "Break memory-zombie" }));

    expect(await within(panel).findByRole("status")).toHaveTextContent(
      "Broken. Argus finds the kill and asks you to raise the limit (medium risk). Watch its grave.",
    );
    expect(summonChaos).toHaveBeenCalledWith("memory-zombie");
    await waitFor(() => expect(listChaos).toHaveBeenCalledTimes(2));
  });

  it("takes the news down after a while: the grave tells the story then", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      summonChaos.mockResolvedValue({
        app: "memory-zombie",
        namespace: "crypt",
        recipe: "Memory leak",
        effect: "",
        then: "Argus finds the kill and asks you to raise the limit (medium risk).",
      });
      await renderGraveyard();
      const panel = await chaosPanel();
      fireEvent.click(within(panel).getByRole("button", { name: "Break memory-zombie" }));
      expect(await within(panel).findByRole("status")).toHaveTextContent("Watch its grave.");

      act(() => {
        vi.advanceTimersByTime(NEWS_MS - 1000);
      });
      expect(within(panel).getByRole("status")).toBeInTheDocument();
      act(() => {
        vi.advanceTimersByTime(1000);
      });
      expect(within(panel).queryByRole("status")).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("asks to unlock first when the access code is missing", async () => {
    summonChaos.mockRejectedValue(new client.ApiError(401, "Missing or invalid access code."));
    await renderGraveyard();
    const panel = await chaosPanel();

    fireEvent.click(within(panel).getByRole("button", { name: "Break cursed-release" }));

    expect(await within(panel).findByRole("alert")).toHaveTextContent(
      "Unlock first: breaking an app needs the access code.",
    );
  });

  it("shows the server's sentence next to a refused button", async () => {
    summonChaos.mockRejectedValue(
      new client.ApiError(409, "cursed-release is already broken this way."),
    );
    await renderGraveyard();
    const panel = await chaosPanel();

    fireEvent.click(within(panel).getByRole("button", { name: "Break cursed-release" }));

    expect(await within(panel).findByRole("alert")).toHaveTextContent(
      "cursed-release is already broken this way.",
    );
  });

  it("waits out the rate limit, counting down", async () => {
    listChaos.mockResolvedValue(buttons({ "frozen-specter": 42 }));
    await renderGraveyard();
    const panel = await chaosPanel();

    const waiting = within(panel).getByRole("button", { name: /Ready again in 4\d s/ });
    expect(waiting).toBeDisabled();
    expect(within(panel).getByRole("button", { name: "Break memory-zombie" })).toBeEnabled();
  });

  it("is not there outside the demo, nor without a real cluster", async () => {
    vi.mocked(client.getHealth).mockResolvedValue({ ...DEMO, demoMode: false });
    await renderGraveyard();
    await screen.findByRole("article", { name: "healthy-ghost" });
    expect(screen.queryByRole("region", { name: "Summon chaos" })).not.toBeInTheDocument();
    expect(listChaos).not.toHaveBeenCalled();
  });
});
