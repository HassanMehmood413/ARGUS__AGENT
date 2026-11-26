import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import * as client from "./api/client";
import { Root } from "./Root";
import { CONNECT_PATH, JUDGE_GUIDE_URL } from "./lib/site";
import { setReducedMotion } from "./test/browser";
import { makeApp, makeGraveyard, makeIncident } from "./test/fixtures";

vi.mock("./api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api/client")>();
  return {
    ...actual,
    listIncidents: vi.fn(),
    listApps: vi.fn(),
    getIncident: vi.fn(),
    getIncidentEvents: vi.fn(),
    getHealth: vi.fn(),
    openEventStream: vi.fn(),
  };
});

const listIncidents = vi.mocked(client.listIncidents);
const listApps = vi.mocked(client.listApps);
const getIncident = vi.mocked(client.getIncident);
const getIncidentEvents = vi.mocked(client.getIncidentEvents);
const getHealth = vi.mocked(client.getHealth);
const openEventStream = vi.mocked(client.openEventStream);

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Root />
    </MemoryRouter>,
  );
}

describe("The routes (spec phase-5-landing R1)", () => {
  // The landing page is a lazy chunk. Loaded once here, so the test of `/` checks
  // the route and does not race the module's first transform while the other test
  // files run in parallel (it took more than findBy's second at times).
  beforeAll(async () => {
    await import("./pages/LandingPage");
  }, 30_000);

  beforeEach(() => {
    setReducedMotion(true);
    const incident = makeIncident();
    listIncidents.mockResolvedValue([incident]);
    listApps.mockResolvedValue(makeGraveyard([makeApp()]));
    getIncident.mockResolvedValue(incident);
    getIncidentEvents.mockResolvedValue([]);
    getHealth.mockRejectedValue(new Error("not needed"));
    openEventStream.mockReturnValue(() => {});
  });

  afterEach(() => vi.unstubAllEnvs());

  it("opens the landing page at /, without calling the backend", async () => {
    renderAt("/");
    expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent(
      "Your cluster breaks at 3 AM.",
    );
    expect(openEventStream).not.toHaveBeenCalled();
    expect(listIncidents).not.toHaveBeenCalled();
  });

  it("opens the dashboard at /dashboard, which links back to the landing page", async () => {
    renderAt("/dashboard");
    await waitFor(() => expect(openEventStream).toHaveBeenCalled());
    expect(screen.getByRole("link", { name: /argus agent/i })).toHaveAttribute(
      "href",
      "/",
    );
  });

  it("redirects /connect to the landing-page installer without the incident API", async () => {
    renderAt("/connect");
    expect(
      await screen.findByRole("heading", {
        name: /Give your cluster/,
        level: 2,
      }),
    ).toBeInTheDocument();
    expect(openEventStream).not.toHaveBeenCalled();
    expect(listIncidents).not.toHaveBeenCalled();
  });

  it("keeps /incidents/:id, which every notification links to", async () => {
    renderAt("/incidents/inc-1");
    await waitFor(() => expect(getIncident).toHaveBeenCalledWith("inc-1"));
    expect(
      await screen.findByRole("link", { name: /back to the graveyard/i }),
    ).toHaveAttribute("href", "/dashboard");
  });

  it.each(["/", "/connect", "/dashboard", "/incidents", "/incidents/inc-1", "/setup"])(
    "offers the installer without the incident API on the public site at %s",
    async (path) => {
      vi.stubEnv("VITE_ARGUS_PUBLIC_SITE", "1");
      renderAt(path);

      expect(await screen.findByRole("heading", { name: /Give your cluster/ })).toBeInTheDocument();
      expect(screen.queryByRole("link", { name: /open the dashboard/i })).toBeNull();
      const connectLinks = screen.getAllByRole("link", { name: "Connect your cluster" });
      expect(connectLinks).toHaveLength(3);
      for (const link of connectLinks) expect(link).toHaveAttribute("href", CONNECT_PATH);
      expect(screen.getByRole("link", { name: "Try the Memos demo" })).toHaveAttribute(
        "href",
        JUDGE_GUIDE_URL,
      );
      expect(openEventStream).not.toHaveBeenCalled();
      expect(listIncidents).not.toHaveBeenCalled();
      expect(getIncident).not.toHaveBeenCalled();
    },
  );
});
