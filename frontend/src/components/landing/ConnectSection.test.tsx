import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { DEFAULT_IMAGE, FILE_NAME } from "@/lib/install";

import { ConnectSection } from "./ConnectSection";

function openPage() {
  return render(
    <MemoryRouter>
      <ConnectSection />
    </MemoryRouter>,
  );
}

function createFile() {
  fireEvent.click(
    screen.getByRole("button", { name: "Create my install file" }),
  );
}

describe("Connect your cluster", () => {
  it.each([
    ["Claude", "sk-ant-test"],
    ["Gemini", "AIza-test"],
    ["Grok", "xai-test"],
  ])("offers %s with a matching API key", (name, key) => {
    openPage();
    fireEvent.click(screen.getByRole("radio", { name }));
    fireEvent.change(screen.getByLabelText(`${name} API key`), {
      target: { value: key },
    });
    createFile();
    expect(
      screen.getByRole("heading", { name: "Your install file is ready." }),
    ).toBeInTheDocument();
  });

  it("requires one channel's credentials and clears the previous channel", () => {
    openPage();
    fireEvent.click(
      screen.getByRole("radio", { name: "Telegram" }),
    );
    fireEvent.change(screen.getByLabelText("Telegram bot token"), {
      target: { value: "123:made-up-token-with-thirty-characters" },
    });
    fireEvent.change(screen.getByLabelText("Telegram chat ID"), {
      target: { value: "42" },
    });
    fireEvent.click(screen.getByRole("radio", { name: "Slack" }));
    expect(
      screen.queryByLabelText("Telegram bot token"),
    ).not.toBeInTheDocument();
    expect(screen.getByLabelText("Slack incoming webhook")).toHaveValue("");
    createFile();
    expect(screen.getByLabelText("Slack incoming webhook")).toHaveFocus();
    fireEvent.click(screen.getByRole("radio", { name: "Dashboard only" }));
    createFile();
    expect(
      screen.getByText(/Notifications: Dashboard only/),
    ).toBeInTheDocument();
  });

  it("fills safe manual commands from the chosen context and dashboard port", () => {
    openPage();
    createFile();
    expect(
      screen.queryByRole("button", { name: "Copy install commands" }),
    ).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Kubernetes context"), {
      target: { value: "kind-company" },
    });
    expect(
      screen.getAllByText(
        /kubectl --context=kind-company apply -f argus-install.yaml/,
      ).length,
    ).toBeGreaterThan(0);
    fireEvent.change(screen.getByLabelText("Local dashboard port"), {
      target: { value: "8001" },
    });
    expect(
      screen.getByRole("link", { name: /Open localhost:8001/ }),
    ).toHaveAttribute("href", "http://localhost:8001/dashboard");
    expect(
      screen.getByText(
        "kubectl --context=kind-company -n argus port-forward svc/argus 8001:8000",
      ),
    ).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Kubernetes context"), {
      target: { value: "prod; run-something" },
    });
    expect(screen.getByLabelText("Kubernetes context")).toHaveAttribute(
      "aria-invalid",
      "true",
    );
    expect(
      screen.queryByRole("button", { name: "Copy install commands" }),
    ).not.toBeInTheDocument();
  });

  it("creates a private download without sending choices or saving credentials", async () => {
    const fetch = vi.fn();
    vi.stubGlobal("fetch", fetch);
    const local = vi.spyOn(Storage.prototype, "setItem");
    const blobUrl = vi.fn((_blob: Blob) => "blob:install");
    const revoke = vi.fn();
    vi.stubGlobal(
      "URL",
      class extends URL {
        static createObjectURL = blobUrl;
        static revokeObjectURL = revoke;
      },
    );
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});
    openPage();
    fireEvent.change(screen.getByLabelText("Watched namespaces"), {
      target: { value: "shop, payments" },
    });
    fireEvent.click(screen.getByRole("radio", { name: "OpenAI" }));
    fireEvent.change(screen.getByLabelText("OpenAI API key"), {
      target: { value: "sk-proj-made-up" },
    });
    createFile();
    expect(
      screen.getByRole("heading", { name: "Your install file is ready." }),
    ).toHaveFocus();
    const code = screen.getByLabelText("Your access code");
    expect(code).toHaveAttribute("type", "password");
    expect((code as HTMLInputElement).value).toMatch(/^[\w-]{32}$/);
    fireEvent.click(
      screen.getByRole("button", { name: `Download ${FILE_NAME}` }),
    );
    expect(click).toHaveBeenCalledOnce();
    expect(click.mock.instances[0]).toHaveAttribute("download", FILE_NAME);
    const blob = blobUrl.mock.calls[0]?.[0];
    expect(blob?.type).toBe("application/yaml;charset=utf-8");
    const file = await new Promise<string>((resolve) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.readAsText(blob!);
    });
    expect(file).toContain('WATCHED_NAMESPACES: "shop,payments"');
    expect(file).toContain('DRY_RUN: "true"');
    expect(file).toContain('OPENAI_API_KEY: "sk-proj-made-up"');
    expect(file).toContain(`image: ${DEFAULT_IMAGE}`);
    expect(fetch).not.toHaveBeenCalled();
    expect(local).not.toHaveBeenCalled();
  });

  it("opens and focuses an invalid field inside a collapsed section", () => {
    openPage();
    const image = screen.getByLabelText("Container image");
    fireEvent.change(image, { target: { value: "bad image" } });
    createFile();
    expect(image).toHaveFocus();
    expect(image.closest("details")).toHaveAttribute("open");
    expect(image).toHaveAttribute("aria-invalid", "true");
    expect(
      screen.queryByRole("button", { name: `Download ${FILE_NAME}` }),
    ).not.toBeInTheDocument();
  });

  it("keeps live mode and namespaces when the user edits a prepared install", () => {
    openPage();
    fireEvent.click(screen.getByRole("radio", { name: /Live fixes/ }));
    fireEvent.change(screen.getByLabelText("Watched namespaces"), {
      target: { value: "shop" },
    });
    createFile();
    expect(screen.getByText(/Live fixes are enabled/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Change choices" }));
    expect(screen.getByRole("radio", { name: /Live fixes/ })).toBeChecked();
    expect(screen.getByLabelText("Watched namespaces")).toHaveValue("shop");
  });

  it("clears the previous provider's credentials when changing diagnosis provider", () => {
    openPage();
    fireEvent.click(screen.getByRole("radio", { name: "OpenAI" }));
    fireEvent.change(screen.getByLabelText("OpenAI API key"), {
      target: { value: "sk-proj-made-up" },
    });
    fireEvent.click(screen.getByRole("radio", { name: "OpenRouter" }));
    expect(screen.getByLabelText("OpenRouter API key")).toHaveValue("");
    createFile();
    expect(screen.getByLabelText("OpenRouter API key")).toHaveFocus();
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Check the highlighted fields",
    );
  });
});
