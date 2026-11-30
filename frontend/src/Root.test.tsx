import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { Link, MemoryRouter } from "react-router-dom";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import * as client from "./api/client";
import { Root } from "./Root";
import { CONNECT_PATH, CONNECT_SIGN_IN_PATH } from "./lib/site";
import { setReducedMotion } from "./test/browser";
import { makeApp, makeGraveyard, makeIncident } from "./test/fixtures";

const { useAuth } = vi.hoisted(() => ({ useAuth: vi.fn() }));
vi.mock("@clerk/react", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@clerk/react")>()),
  ClerkProvider: ({ children }: { children: ReactNode }) => children,
  SignIn: ({ signUpUrl }: { signUpUrl: string }) => <><p>Hosted Clerk sign-in</p><Link to={signUpUrl}>Sign up</Link></>,
  SignUp: ({ signInUrl }: { signInUrl: string }) => <><p>Hosted Clerk sign-up</p><Link to={signInUrl}>Sign in</Link></>,
  UserButton: () => <button type="button">Account</button>,
  useAuth,
}));

vi.mock("./api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api/client")>();
  return {
    ...actual,
    listIncidents: vi.fn(),
    listApps: vi.fn(),
    getIncident: vi.fn(),
    getIncidentEvents: vi.fn(),
    getHealth: vi.fn(),
    getDashboardAuthConfig: vi.fn(),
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
    vi.stubEnv("VITE_CLERK_PUBLISHABLE_KEY", "");
    setReducedMotion(true);
    const incident = makeIncident();
    listIncidents.mockResolvedValue([incident]);
    listApps.mockResolvedValue(makeGraveyard([makeApp()]));
    getIncident.mockResolvedValue(incident);
    getIncidentEvents.mockResolvedValue([]);
    getHealth.mockRejectedValue(new Error("not needed"));
    vi.mocked(client.getDashboardAuthConfig).mockResolvedValue({
      required: false,
      publishableKey: "",
      organizationId: "",
    });
    openEventStream.mockReturnValue(() => {});
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
    sessionStorage.clear();
  });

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
      await screen.findByRole("link", { name: /back to applications/i }),
    ).toHaveAttribute("href", "/dashboard");
  });

  it.each([false, true])("keeps hosted navigation correct with a signed-in state of %s", async (isSignedIn) => {
    vi.stubEnv("VITE_ARGUS_PUBLIC_SITE", "1");
    vi.stubEnv("VITE_CLERK_PUBLISHABLE_KEY", "clerk-test-key");
    useAuth.mockReturnValue({ isLoaded: true, isSignedIn, userId: "user_test", sessionId: "sess_test", getToken: async () => "test-token" });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ userId: "user_test", workspace: { id: "workspace_test" } })));
    renderAt("/");

    const heading = await screen.findByRole("heading", { level: 1 });
    const navigation = within(screen.getByRole("navigation", { name: "Main" }));
    expect(navigation.getByRole("link", { name: "Dashboard" })).toHaveAttribute("href", "/dashboard");
    expect(navigation.queryByRole("link", { name: "Login" })).toBeNull();
    const hero = within(heading.closest("section")!);
    const dashboard = hero.getByRole("link", { name: "Open the dashboard" });
    expect(dashboard).toHaveAttribute("href", "/dashboard");
    fireEvent.click(dashboard);
    if (isSignedIn) {
      expect(await screen.findByRole("heading", { name: "Clusters" })).toBeVisible();
    } else {
      expect(await screen.findByText("Hosted Clerk sign-in")).toBeVisible();
    }
  });

  it.each(["/connect", "/setup"])("keeps hosted %s public and redirects only when the guest requests the install file", async (path) => {
    vi.stubEnv("VITE_ARGUS_PUBLIC_SITE", "1");
    vi.stubEnv("VITE_CLERK_PUBLISHABLE_KEY", "clerk-test-key");
    useAuth.mockReturnValue({ isLoaded: true, isSignedIn: false });
    const fetch = vi.fn();
    vi.stubGlobal("fetch", fetch);
    renderAt(path);

    const setup = within(await screen.findByRole("region", { name: "Connect your cluster" }));
    fireEvent.change(setup.getByLabelText("Cluster name"), { target: { value: "Demo shop" } });
    fireEvent.change(setup.getByLabelText("Watched namespaces"), { target: { value: "shop" } });
    fireEvent.change(setup.getByLabelText("External alerts"), { target: { value: "telegram" } });
    expect(setup.queryByLabelText("Telegram bot token")).toBeNull();
    expect(setup.queryByRole("button", { name: /^Download argus-install/ })).toBeNull();
    expect(screen.queryByText("Hosted Clerk sign-in")).toBeNull();
    fireEvent.click(setup.getByRole("button", { name: "Sign in to download" }));

    expect(await screen.findByText("Hosted Clerk sign-in")).toBeVisible();
    expect(screen.getByRole("link", { name: "Back to cluster setup" })).toHaveAttribute("href", CONNECT_PATH);
    fireEvent.click(screen.getByRole("link", { name: "Sign up" }));
    expect(await screen.findByText("Hosted Clerk sign-up")).toBeVisible();
    expect(screen.getByRole("link", { name: "Sign in" })).toHaveAttribute("href", CONNECT_SIGN_IN_PATH);
    expect(fetch).not.toHaveBeenCalled();
  });

  it("returns an authenticated visitor to their draft and prepares a private install file", async () => {
    vi.stubEnv("VITE_ARGUS_PUBLIC_SITE", "1");
    vi.stubEnv("VITE_CLERK_PUBLISHABLE_KEY", "clerk-test-key");
    useAuth.mockReturnValue({ isLoaded: true, isSignedIn: true, sessionId: "sess_test", getToken: async () => "test-token" });
    sessionStorage.setItem("argus.hosted-connect.draft", "name=Demo+shop&namespaces=shop&channel=telegram");
    const fetch = vi.fn().mockResolvedValue(Response.json({
      cluster: { id: "cluster-test", name: "Demo shop", namespaces: ["shop"], lastSeenAt: null },
      syncUrl: "https://example.com/api/v1/cluster-sync",
      token: "example-connection-token",
    }, { status: 201 }));
    vi.stubGlobal("fetch", fetch);
    renderAt(CONNECT_SIGN_IN_PATH);

    const setup = within(await screen.findByRole("region", { name: "Connect your cluster" }));
    expect(setup.getByLabelText("Cluster name")).toHaveValue("Demo shop");
    expect(setup.getByLabelText("Watched namespaces")).toHaveValue("shop");
    expect(setup.getByLabelText("External alerts")).toHaveValue("telegram");
    fireEvent.change(setup.getByLabelText("Telegram bot token"), { target: { value: "123:" + "a".repeat(35) } });
    fireEvent.change(setup.getByLabelText("Telegram chat ID"), { target: { value: "12345" } });
    fireEvent.click(setup.getByRole("button", { name: "Create install file" }));
    expect(await setup.findByRole("button", { name: "Download argus-install.yaml" })).toBeVisible();
    expect(fetch).toHaveBeenCalledExactlyOnceWith("/api/v1/clusters", {
      method: "POST",
      headers: { Authorization: "Bearer test-token", "Content-Type": "application/json" },
      body: JSON.stringify({ name: "Demo shop", namespaces: ["shop"] }),
    });
    expect(sessionStorage.getItem("argus.hosted-connect.draft")).toBeNull();
  });

  it("swaps account forms inside the same page and card", async () => {
    vi.stubEnv("VITE_ARGUS_PUBLIC_SITE", "1");
    vi.stubEnv("VITE_CLERK_PUBLISHABLE_KEY", "clerk-test-key");
    useAuth.mockReturnValue({ isLoaded: true, isSignedIn: false });
    renderAt("/sign-in");

    await screen.findByText("Hosted Clerk sign-in");
    const page = screen.getByRole("main");
    const card = screen.getByRole("region", { name: "Account access" });
    fireEvent.click(within(card).getByRole("link", { name: "Sign up" }));
    expect(await within(card).findByText("Hosted Clerk sign-up")).toBeVisible();
    expect(screen.getByRole("main")).toBe(page);

    fireEvent.click(within(card).getByRole("link", { name: "Sign in" }));
    expect(await within(card).findByText("Hosted Clerk sign-in")).toBeVisible();
    expect(screen.getByRole("main")).toBe(page);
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
      const sourceLinks = screen.getAllByRole("link", { name: /^(Source on )?GitHub$/ });
      expect(sourceLinks).toHaveLength(3);
      for (const link of sourceLinks) {
        expect(link).toHaveAttribute("href", "https://github.com/HassanMehmood413/ARGUS__AGENT");
      }
      expect(openEventStream).not.toHaveBeenCalled();
      expect(listIncidents).not.toHaveBeenCalled();
      expect(getIncident).not.toHaveBeenCalled();
    },
  );
});
