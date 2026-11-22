import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as client from "../api/client";
import { makeIncident } from "../test/fixtures";
import { ApprovalModal } from "./ApprovalModal";

vi.mock("../api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api/client")>();
  return { ...actual, postDecision: vi.fn() };
});

const postDecision = vi.mocked(client.postDecision);

function renderModal() {
  const onClose = vi.fn();
  const onDecided = vi.fn();
  render(<ApprovalModal incident={makeIncident()} onClose={onClose} onDecided={onDecided} />);
  return { onClose, onDecided };
}

beforeEach(() => {
  postDecision.mockReset();
});

describe("ApprovalModal", () => {
  it("puts everything needed to decide on one screen", () => {
    renderModal();

    const dialog = screen.getByRole("dialog", { name: "Seal the Ritual" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(screen.getByText(/killed by the kernel for exceeding its memory limit/)).toBeVisible();
    expect(screen.getByText("last termination reason: OOMKilled")).toBeVisible();
    expect(screen.getByText("Set memory limit")).toBeVisible();
    expect(screen.getByText("Medium risk")).toBeVisible();
    expect(screen.getByText(/Raises the memory limit from 64Mi to 128Mi/)).toBeVisible();
    expect(screen.getByText("Confidence: 100%")).toBeVisible();
  });

  it("says in plain words what each button does", () => {
    renderModal();

    expect(screen.getByRole("button", { name: /seal the ritual.*approve: apply this fix/i }))
      .toBeVisible();
    expect(screen.getByRole("button", { name: /banish.*reject: change nothing/i })).toBeVisible();
  });

  it("approves with the typed reason", async () => {
    postDecision.mockResolvedValue(makeIncident({ status: "investigating" }));
    const { onDecided } = renderModal();

    fireEvent.change(screen.getByLabelText(/reason/i), { target: { value: "limit is too low" } });
    fireEvent.click(screen.getByRole("button", { name: /seal the ritual/i }));

    await waitFor(() => expect(onDecided).toHaveBeenCalledOnce());
    expect(postDecision).toHaveBeenCalledWith("inc-1", true, "limit is too low");
  });

  it("rejects when Banish is chosen", async () => {
    postDecision.mockResolvedValue(makeIncident({ status: "investigating" }));
    const { onDecided } = renderModal();

    fireEvent.click(screen.getByRole("button", { name: /banish/i }));

    await waitFor(() => expect(onDecided).toHaveBeenCalledOnce());
    expect(postDecision).toHaveBeenCalledWith("inc-1", false, "");
  });

  it("explains a decision that was already taken instead of failing silently", async () => {
    postDecision.mockRejectedValue(new client.ApiError(409, "Cannot record a decision."));
    const { onDecided } = renderModal();

    fireEvent.click(screen.getByRole("button", { name: /seal the ritual/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "A decision was already recorded for this incident.",
    );
    expect(onDecided).not.toHaveBeenCalled();
  });

  it("shows other errors and lets the user try again", async () => {
    postDecision.mockRejectedValue(new Error("Network down"));
    renderModal();

    fireEvent.click(screen.getByRole("button", { name: /banish/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Network down");
    expect(screen.getByRole("button", { name: /banish/i })).toBeEnabled();
  });

  it("closes on Escape and on 'Decide later' without deciding", () => {
    const { onClose } = renderModal();

    fireEvent.keyDown(document, { key: "Escape" });
    fireEvent.click(screen.getByRole("button", { name: /decide later/i }));

    expect(onClose).toHaveBeenCalledTimes(2);
    expect(postDecision).not.toHaveBeenCalled();
  });

  it("moves keyboard focus into the dialog", () => {
    renderModal();
    expect(screen.getByRole("dialog")).toHaveFocus();
  });
});
