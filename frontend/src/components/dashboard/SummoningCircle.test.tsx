import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as client from "../../api/client";
import { App } from "../../App";
import { IncidentsProvider } from "../../state/IncidentsProvider";
import type { Components } from "../../types/status";

vi.mock("../../api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../api/client")>();
  return {
    ...actual,
    listIncidents: vi.fn(),
    listApps: vi.fn(),
    getHealth: vi.fn(),
    getComponents: vi.fn(),
    openEventStream: vi.fn(),
  };
});

const getComponents = vi.mocked(client.getComponents);

const SNIPPET = "receivers:\n  - name: argus\n    webhook_configs:\n      - url: x\n";
const RULES = "apiVersion: monitoring.coreos.com/v1\nkind: PrometheusRule\n";

function components(overrides: Partial<Components> = {}): Components {
  return {
    checkedAt: "2026-11-23T12:00:00Z",
    kubernetes: {
      mode: "real",
      ok: true,
      namespaces: [
        {
          namespace: "crypt",
          ok: true,
          message: "5 apps",
          apps: ["crash-wraith", "cursed-release", "frozen-specter", "healthy-ghost", "memory-zombie"],
        },
      ],
    },
    prometheus: { ok: true, message: "Answered in 18 ms.", address: "http://localhost:9090" },
    llm: {
      ok: true,
      provider: "openai",
      model: "openai/gpt-4o-mini",
      message: "The last diagnosis came from the model.",
    },
    notifications: { slack: false, webhook: false, telegram: true, telegramApprovals: true },
    alertRules: RULES,
    alertmanagerSnippet: SNIPPET,
    ...overrides,
  };
}

async function renderSetup() {
  render(
    <MemoryRouter initialEntries={["/setup"]}>
      <IncidentsProvider>
        <App />
      </IncidentsProvider>
    </MemoryRouter>,
  );
  await waitFor(() => expect(client.openEventStream).toHaveBeenCalled());
}

function card(name: string): HTMLElement {
  const heading = screen.getByRole("heading", { level: 3, name });
  const item = heading.closest("li");
  if (!item) {
    throw new Error(`no card for ${name}`);
  }
  return item;
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(client.listIncidents).mockResolvedValue([]);
  vi.mocked(client.listApps).mockResolvedValue({ apps: [], problems: [], checkedAt: "" });
  vi.mocked(client.getHealth).mockResolvedValue({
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
  vi.mocked(client.openEventStream).mockReturnValue(() => {});
  getComponents.mockResolvedValue(components());
});

describe("the Summoning Circle (spec phase-5-haunted-ui R3)", () => {
  it("says in words whether each part is connected", async () => {
    await renderSetup();

    expect(
      await screen.findByRole("heading", { level: 1, name: "The Summoning Circle" }),
    ).toBeVisible();
    // The page's heading shows before the checks arrive (the page itself loads lazily).
    await screen.findByRole("heading", { level: 3, name: "Kubernetes" });
    const kubernetes = card("Kubernetes");
    expect(within(kubernetes).getAllByText("Connected")[0]).toBeVisible();
    expect(kubernetes).toHaveTextContent("crypt5 apps");
    expect(kubernetes).toHaveTextContent("crash-wraith, cursed-release, frozen-specter");
    expect(card("Prometheus")).toHaveTextContent("Answered in 18 ms.http://localhost:9090");
    expect(card("Diagnosis")).toHaveTextContent("openai/gpt-4o-mini");
    expect(card("Diagnosis")).toHaveTextContent("Checking never calls the model");
    const notifications = card("Notifications");
    expect(notifications).toHaveTextContent("TelegramSet upApprove and Reject work from the chat");
    expect(notifications).toHaveTextContent("SlackNot set up");
  });

  it("names what needs attention, and what to do about it", async () => {
    const message =
      "Argus may not read this namespace. Bind the argus-agent ClusterRole there with a RoleBinding (see deploy/argus-rbac.yaml).";
    getComponents.mockResolvedValue(
      components({
        kubernetes: {
          mode: "real",
          ok: false,
          namespaces: [{ namespace: "payments", ok: false, message, apps: [] }],
        },
        llm: {
          ok: false,
          provider: "openai",
          model: "openai/gpt-4o-mini",
          message: "The last diagnosis fell back to the built-in rules: the model did not answer.",
        },
      }),
    );
    await renderSetup();

    const kubernetes = await waitFor(() => card("Kubernetes"));
    expect(within(kubernetes).getByText("Needs attention")).toBeVisible();
    expect(kubernetes).toHaveTextContent(message);
    expect(within(card("Diagnosis")).getByText("Needs attention")).toBeVisible();
  });

  it("says how Argus runs, with the line under which it never acts alone", async () => {
    await renderSetup();
    const mode = await screen.findByRole("region", { name: "How Argus runs" });
    expect(mode).toHaveTextContent("Dry run: Argus says what it would do and changes nothing");
    expect(mode).toHaveTextContent("only a low-risk fix, and only above 80% confidence");
  });

  it("offers the alert rules to copy first, then the Alertmanager configuration", async () => {
    const writeText = vi.fn(() => Promise.resolve());
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    await renderSetup();

    const rules = await screen.findByRole("region", { name: "1. Tell Prometheus when to call Argus" });
    const snippet = screen.getByRole("region", { name: "2. Send the alerts to Argus" });
    // The rules come first on the page: Prometheus fires, then Alertmanager sends.
    expect(rules.compareDocumentPosition(snippet) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(rules).getByText(/kind: PrometheusRule/)).toBeVisible();
    expect(rules).toHaveTextContent("kubectl apply -f argus-alert-rules.yaml");

    fireEvent.click(within(rules).getByRole("button", { name: /^Copy/ }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(RULES));
    expect(await within(rules).findByRole("button", { name: /^Copied/ })).toBeVisible();

    expect(within(snippet).getByText(/name: argus/)).toBeVisible();
    fireEvent.click(within(snippet).getByRole("button", { name: /^Copy/ }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(SNIPPET));
    expect(await within(snippet).findByRole("button", { name: /^Copied/ })).toBeVisible();
  });

  it("checks again when asked, and offers Test Argus", async () => {
    await renderSetup();
    await waitFor(() => expect(getComponents).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByRole("button", { name: "Check again" }));
    await waitFor(() => expect(getComponents).toHaveBeenCalledTimes(2));

    expect(screen.getByRole("form", { name: "Summon test incident" })).toBeVisible();
  });

  it("is a page of the dashboard", async () => {
    await renderSetup();
    expect(screen.getByRole("link", { name: "Summoning Circle" })).toHaveAttribute(
      "href",
      "/setup",
    );
    await waitFor(() => expect(document.title).toBe("The Summoning Circle · Argus Agent"));
  });

  it("says on every page when today's model budget is used up", async () => {
    const health = await client.getHealth();
    vi.mocked(client.getHealth).mockResolvedValue({ ...health, llmBudgetReached: true });
    await renderSetup();
    expect(
      await screen.findByText(
        "Today's model budget is used up: until midnight UTC the built-in rules diagnose, and every fix waits for a person.",
      ),
    ).toBeVisible();
  });
});
