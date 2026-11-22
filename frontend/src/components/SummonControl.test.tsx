import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as client from "../api/client";
import { makeIncident } from "../test/fixtures";
import { SummonControl } from "./SummonControl";

vi.mock("../api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api/client")>();
  return { ...actual, summonIncident: vi.fn() };
});

const summonIncident = vi.mocked(client.summonIncident);

beforeEach(() => {
  summonIncident.mockReset();
});

describe("SummonControl", () => {
  it("offers the four scenarios and explains the selected one", () => {
    render(<SummonControl onSummoned={vi.fn()} />);

    const options = screen.getAllByRole("option").map((option) => option.textContent);
    expect(options).toEqual(["Crash loop", "Out of memory", "Bad release", "Not responding"]);
    expect(screen.getByText(/hands it to a human/i)).toBeVisible();

    fireEvent.change(screen.getByLabelText("Scenario"), { target: { value: "oom" } });
    expect(screen.getByText(/needs your approval/i)).toBeVisible();

    fireEvent.change(screen.getByLabelText("Scenario"), { target: { value: "not_responding" } });
    expect(screen.getByText(/frozen-specter runs but answers nothing/i)).toBeVisible();
    expect(screen.getByText(/applied automatically/i)).toBeVisible();
  });

  it("summons the default crash-loop scenario", async () => {
    summonIncident.mockResolvedValue(makeIncident());
    const onSummoned = vi.fn();
    render(<SummonControl onSummoned={onSummoned} />);

    fireEvent.click(screen.getByRole("button", { name: "Summon test incident" }));

    await waitFor(() => expect(onSummoned).toHaveBeenCalledOnce());
    expect(summonIncident).toHaveBeenCalledWith("crash_loop");
  });

  it("summons the scenario that was picked", async () => {
    summonIncident.mockResolvedValue(makeIncident());
    render(<SummonControl onSummoned={vi.fn()} />);

    fireEvent.change(screen.getByLabelText("Scenario"), { target: { value: "bad_release" } });
    fireEvent.click(screen.getByRole("button", { name: "Summon test incident" }));

    await waitFor(() => expect(summonIncident).toHaveBeenCalledWith("bad_release"));
  });

  it("shows the backend's message when the incident cannot be created", async () => {
    summonIncident.mockRejectedValue(new client.ApiError(403, "Namespace 'x' is not watched."));
    const onSummoned = vi.fn();
    render(<SummonControl onSummoned={onSummoned} />);

    fireEvent.click(screen.getByRole("button", { name: "Summon test incident" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Namespace 'x' is not watched.");
    expect(onSummoned).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Summon test incident" })).toBeEnabled();
  });
});
