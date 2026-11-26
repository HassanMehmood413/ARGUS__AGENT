import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { makeApp, makeHealthyApp } from "../../test/fixtures";
import type { AppGrave } from "../../types/apps";
import { Grave } from "./Grave";

function renderGrave(app: AppGrave, onReview = vi.fn()) {
  render(
    <MemoryRouter>
      <Grave app={app} onReview={onReview} />
    </MemoryRouter>,
  );
  return { grave: screen.getByRole("article", { name: app.name }), onReview };
}

describe("a grave", () => {
  it("says the app, its state in words and one line of detail", () => {
    const { grave } = renderGrave(makeHealthyApp());
    expect(within(grave).getByRole("heading", { name: "healthy-ghost" })).toBeVisible();
    expect(within(grave).getByText("Healthy")).toBeVisible();
    expect(within(grave).getByText("1 of 1 ready")).toBeVisible();
    // A calm grave: no fog, no frost, no eyes, nothing to press.
    expect(within(grave).queryByTestId("grave-fog")).not.toBeInTheDocument();
    expect(within(grave).queryByTestId("owl-eyes")).not.toBeInTheDocument();
    expect(within(grave).queryByRole("button")).not.toBeInTheDocument();
    expect(within(grave).queryByRole("link")).not.toBeInTheDocument();
  });

  it("offers the review on a grave waiting for approval", () => {
    const { grave, onReview } = renderGrave(makeApp());
    expect(within(grave).getByText("Needs your approval")).toBeVisible();
    expect(within(grave).getByText("Wants to raise its memory limit (medium risk)")).toBeVisible();

    fireEvent.click(within(grave).getByRole("button", { name: "Review fix for memory-zombie" }));

    expect(onReview).toHaveBeenCalledWith("inc-1");
    expect(within(grave).getByRole("link", { name: "View incident for memory-zombie" })).toHaveAttribute(
      "href",
      "/incidents/inc-1",
    );
  });

  it("raises fog over a broken grave, as thick as the incident is severe", () => {
    const { grave } = renderGrave(
      makeApp({
        state: "crash_loop",
        detail: "Crashes on start: 42 restarts, exit code 1",
        severity: "critical",
      }),
    );
    expect(within(grave).getByText("Crash loop")).toBeVisible();
    const fog = within(grave).getByTestId("grave-fog");
    expect(fog).toHaveAttribute("data-severity", "critical");
    expect(fog).toHaveClass("opacity-100");
    expect(fog).toHaveAttribute("aria-hidden", "true");
    // Broken, not waiting for approval: only the case file is offered.
    expect(within(grave).queryByRole("button")).not.toBeInTheDocument();
    expect(within(grave).getByRole("link", { name: "View incident for memory-zombie" })).toBeVisible();
  });

  it("puts frost on a grave that does not respond", () => {
    const { grave } = renderGrave(
      makeApp({
        state: "not_responding",
        detail: "Running, but it does not answer its readiness check",
        incident: null,
      }),
    );
    expect(within(grave).getByText("Not responding")).toBeVisible();
    expect(within(grave).getByTestId("grave-frost")).toBeInTheDocument();
    expect(within(grave).getByTestId("grave-fog")).toBeInTheDocument();
  });

  it("opens the owl's eyes over a grave Argus works on", () => {
    const { grave } = renderGrave(makeApp({ state: "fixing", detail: "Applying the fix: restart it" }));
    expect(within(grave).getByText("Applying fix")).toBeVisible();
    expect(within(grave).getByTestId("owl-eyes")).toHaveAttribute("aria-hidden", "true");
    expect(within(grave).queryByTestId("grave-fog")).not.toBeInTheDocument();
  });
});
