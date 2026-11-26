import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as client from "../../api/client";
import { makeIncident } from "../../test/fixtures";
import type { Incident } from "../../types/incident";
import { RitualDialog } from "./RitualDialog";

vi.mock("../../api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../api/client")>();
  return { ...actual, postDecision: vi.fn() };
});

const postDecision = vi.mocked(client.postDecision);

function renderModal(incident: Incident = makeIncident()) {
  const onClose = vi.fn();
  const onDecided = vi.fn();
  const view = render(
    <RitualDialog incident={incident} threshold={0.8} onClose={onClose} onDecided={onDecided} />,
  );
  return { onClose, onDecided, view };
}

beforeEach(() => {
  postDecision.mockReset();
  window.sessionStorage.clear();
});

function typeName(name = "Ada") {
  fireEvent.change(screen.getByLabelText("Your name"), { target: { value: name } });
}

describe("RitualDialog", () => {
  it("puts everything needed to decide on one screen", () => {
    renderModal();

    const dialog = screen.getByRole("dialog", { name: "Review the fix" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(dialog).toHaveAccessibleDescription("For memory-zombie in namespace crypt.");
    expect(screen.getByText(/killed by the kernel for exceeding its memory limit/)).toBeVisible();
    expect(screen.getByText("last termination reason: OOMKilled")).toBeVisible();
    expect(screen.getByText("Set memory limit")).toBeVisible();
    expect(screen.getByText("Medium risk")).toBeVisible();
    expect(screen.getByText(/Raises the memory limit from 64Mi to 128Mi/)).toBeVisible();
    expect(screen.getByRole("meter", { name: "Confidence" })).toHaveAttribute(
      "aria-valuetext",
      "100%, at or above the 80% line",
    );
  });

  it("shows a confidence under the line as under it", () => {
    renderModal(makeIncident({ confidence: 0.55 }));
    expect(screen.getByRole("meter", { name: "Confidence" })).toHaveAttribute(
      "aria-valuetext",
      "55%, below the 80% line",
    );
    expect(screen.getByText("Below 80%, Argus never fixes anything by itself.")).toBeVisible();
  });

  it("keeps the keyboard inside, and gives it back when it closes", () => {
    const opener = document.createElement("button");
    document.body.append(opener);
    opener.focus();
    const { view } = renderModal();

    const dialog = screen.getByRole("dialog");
    const buttons = dialog.querySelectorAll<HTMLElement>("button");
    const last = buttons[buttons.length - 1];
    last?.focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(screen.getByRole("button", { name: "Close" })).toHaveFocus();
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(last).toHaveFocus();

    view.unmount();
    expect(opener).toHaveFocus();
    opener.remove();
  });

  it("says why a fix that could run by itself waits for a human", () => {
    const incident = makeIncident({
      proposedAction: "restart_deployment",
      risk: "low",
      heldBack: {
      reason: "cooldown",
      fixedAt: "2026-11-23T10:42:00+00:00",
      incidentId: "inc-0",
      action: "restart_deployment",
      until: "2026-11-23T11:12:00+00:00",
      minutes: 30,
      note: "Not applied automatically: frozen-specter was fixed at 10:42 UTC (restart_deployment, incident inc-0); within 30 minutes of a fix a human decides.",
    },
    });
    renderModal(incident);

    expect(screen.getByText(/Not applied automatically: frozen-specter was fixed/)).toBeVisible();
  });

  it("says why when no pod of the app could be seen", () => {
    const incident = makeIncident({
      heldBack: {
        reason: "pod_not_found",
        note:
          "Not applied automatically: no pod of memory-zombie could be seen for this alert " +
          "(it named memory-zombie-old), so Argus could not check the app's state; a human decides.",
        fixedAt: null,
        incidentId: null,
        action: null,
        until: null,
        minutes: null,
      },
    });
    renderModal(incident);

    expect(screen.getByText(/no pod of memory-zombie could be seen/)).toBeVisible();
  });

  it("says nothing about a cooldown when there is none", () => {
    renderModal();
    expect(screen.queryByText(/Not applied automatically/)).toBeNull();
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

    typeName();
    fireEvent.change(screen.getByLabelText(/reason/i), { target: { value: "limit is too low" } });
    fireEvent.click(screen.getByRole("button", { name: /seal the ritual/i }));

    await waitFor(() => expect(onDecided).toHaveBeenCalledOnce());
    expect(postDecision).toHaveBeenCalledWith("inc-1", true, "Ada", "limit is too low");
  });

  it("rejects when Banish is chosen", async () => {
    postDecision.mockResolvedValue(makeIncident({ status: "investigating" }));
    const { onDecided } = renderModal();

    typeName();
    fireEvent.click(screen.getByRole("button", { name: /banish/i }));

    await waitFor(() => expect(onDecided).toHaveBeenCalledOnce());
    expect(postDecision).toHaveBeenCalledWith("inc-1", false, "Ada", "");
  });

  it("explains a decision that was already taken instead of failing silently", async () => {
    postDecision.mockRejectedValue(new client.ApiError(409, "Cannot record a decision."));
    const { onDecided } = renderModal();

    typeName();
    fireEvent.click(screen.getByRole("button", { name: /seal the ritual/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "A decision was already recorded for this incident.",
    );
    expect(onDecided).not.toHaveBeenCalled();
  });

  it("shows other errors and lets the user try again", async () => {
    postDecision.mockRejectedValue(new Error("Network down"));
    renderModal();

    typeName();
    fireEvent.click(screen.getByRole("button", { name: /banish/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Network down");
    expect(screen.getByRole("button", { name: /banish/i })).toBeEnabled();
  });

  it("asks for a name before it records a decision", () => {
    renderModal();

    fireEvent.click(screen.getByRole("button", { name: /seal the ritual/i }));
    typeName("   ");
    fireEvent.click(screen.getByRole("button", { name: /banish/i }));

    expect(screen.getByRole("alert")).toHaveTextContent(
      "Please give your name: it is recorded with the decision.",
    );
    expect(postDecision).not.toHaveBeenCalled();
  });

  it("does not put a previous person's name into a new decision", () => {
    window.sessionStorage.setItem("argus.approver", "Grace");
    renderModal();
    expect(screen.getByLabelText("Your name")).toHaveValue("");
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
