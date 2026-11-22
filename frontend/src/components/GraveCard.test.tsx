import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { makeIncident } from "../test/fixtures";
import type { Incident } from "../types/incident";
import { GraveCard } from "./GraveCard";

function renderCard(incident: Incident, investigating = false) {
  const onReview = vi.fn();
  render(
    <MemoryRouter>
      <GraveCard incident={incident} investigating={investigating} onReview={onReview} />
    </MemoryRouter>,
  );
  return { onReview };
}

describe("GraveCard", () => {
  it("shows the app, its namespace, pod state, status and severity in words", () => {
    renderCard(makeIncident());

    expect(screen.getByRole("heading", { name: "memory-zombie" })).toBeInTheDocument();
    expect(screen.getByText("Namespace: crypt")).toBeInTheDocument();
    expect(screen.getByText("OOMKilled")).toBeInTheDocument();
    expect(screen.getByText("Waiting for approval")).toBeInTheDocument();
    expect(screen.getByText("Severity: High")).toBeInTheDocument();
  });

  it("shows the proposed fix with its risk", () => {
    renderCard(makeIncident());

    expect(screen.getByText("Proposed fix: Set memory limit")).toBeInTheDocument();
    expect(screen.getByText("Medium risk")).toBeInTheDocument();
  });

  it("thickens the fog with severity", () => {
    renderCard(makeIncident({ severity: "critical" }));
    expect(screen.getByTestId("severity-fog")).toHaveClass("opacity-30");
  });

  it("shows Argus's eyes only while the incident is being investigated", () => {
    const { unmount } = render(
      <MemoryRouter>
        <GraveCard incident={makeIncident()} investigating={false} onReview={vi.fn()} />
      </MemoryRouter>,
    );
    expect(screen.queryByRole("status", { name: /investigating/i })).not.toBeInTheDocument();
    unmount();

    renderCard(makeIncident({ status: "investigating" }), true);
    expect(screen.getByRole("status", { name: /investigating/i })).toBeInTheDocument();
  });

  it("offers 'Review fix' only when the incident waits for approval", () => {
    const { onReview } = renderCard(makeIncident());

    fireEvent.click(screen.getByRole("button", { name: /review fix/i }));

    expect(onReview).toHaveBeenCalledWith("inc-1");
  });

  it("has no review button once the incident is resolved", () => {
    renderCard(makeIncident({ status: "resolved" }));
    expect(screen.queryByRole("button", { name: /review fix/i })).not.toBeInTheDocument();
  });

  it("links to the incident's case file", () => {
    renderCard(makeIncident());
    expect(screen.getByRole("link", { name: /open case file/i })).toHaveAttribute(
      "href",
      "/incidents/inc-1",
    );
  });
});
