import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";

import {
  ALSO_TONIGHT,
  CHAT,
  FACTS,
  FAILURES,
  LOG,
  PITCH,
  TOTALS,
  WITH_ARGUS,
  WITHOUT_ARGUS,
} from "@/components/landing/content";
import { setReducedMotion } from "@/test/browser";

import LandingPage from "./LandingPage";

function renderLanding() {
  return render(
    <MemoryRouter>
      <LandingPage />
    </MemoryRouter>,
  );
}

describe("The landing page", () => {
  beforeEach(() => setReducedMotion(false));

  it("carries the pitch line as its only h1", () => {
    renderLanding();
    const [h1, ...others] = screen.getAllByRole("heading", { level: 1 });
    expect(others).toHaveLength(0);
    expect(h1).toHaveTextContent(`${PITCH.problem}${PITCH.promise}`);
    expect(screen.getByText(PITCH.summary)).toBeVisible();
  });

  it("leads to the dashboard from its navigation, its hero and its end", () => {
    renderLanding();
    const links = screen.getAllByRole("link", { name: /open the dashboard/i });
    expect(links).toHaveLength(3);
    for (const link of links) expect(link).toHaveAttribute("href", "/dashboard");
  });

  it("shows the 3 AM problem: the same incident by hand and with Argus", () => {
    renderLanding();
    expect(
      screen.getByRole("heading", { level: 2, name: /known problems with known fixes/i }),
    ).toBeVisible();
    const without = screen.getByRole("article", { name: "Without Argus" });
    const withArgus = screen.getByRole("article", { name: "With Argus" });
    // The steps, not the clock, which shows the time of the latest one.
    for (const step of WITHOUT_ARGUS) {
      expect(within(within(without).getByRole("list")).getByText(step.time)).toBeInTheDocument();
    }
    for (const step of WITH_ARGUS) {
      expect(within(within(withArgus).getByRole("list")).getByText(step.time)).toBeInTheDocument();
    }
    expect(within(without).getByText("$ kubectl get pods -n crypt")).toBeInTheDocument();
  });

  it("names every failure it knows, once, for screen readers", () => {
    renderLanding();
    expect(screen.getByText(FAILURES.join(", "))).toHaveClass("sr-only");
  });

  it("keeps its headings in order, without skipping a level", () => {
    const { container } = renderLanding();
    const levels = [...container.querySelectorAll("h1, h2, h3, h4, h5, h6")].map((h) =>
      Number(h.tagName[1]),
    );
    expect(levels[0]).toBe(1);
    levels.forEach((level, i) => {
      if (i > 0) expect(level).toBeLessThanOrEqual((levels[i - 1] ?? 1) + 1);
    });
  });

  it("states only the facts of content.ts (Property 2)", () => {
    renderLanding();
    const numbers = screen.getByRole("region", { name: "Argus in numbers" });
    const stated = within(numbers)
      .getAllByRole("definition")
      .map((dd) => dd.querySelector(".sr-only")?.textContent);
    expect(stated).toEqual(
      FACTS.map((f) => `${f.prefix ?? ""}${f.value.toLocaleString("en-US")}${f.suffix}`),
    );
  });

  it("offers to replay the night, as motion is allowed", () => {
    renderLanding();
    expect(screen.getByRole("button", { name: /replay the night/i })).toBeVisible();
  });
});

describe("The landing page with reduced motion (Property 1)", () => {
  beforeEach(() => setReducedMotion(true));

  it("draws no particles", () => {
    const { container } = renderLanding();
    expect(container.querySelector("canvas")).toBeNull();
  });

  it("shows the whole conversation at once", () => {
    renderLanding();
    const phone = screen.getByRole("figure");
    for (const message of CHAT) {
      expect(within(phone).getByText(message.headline)).toBeInTheDocument();
    }
  });

  it("shows both nights in full, with their final clocks and totals", () => {
    renderLanding();
    const without = screen.getByRole("article", { name: "Without Argus" });
    const withArgus = screen.getByRole("article", { name: "With Argus" });
    for (const step of WITHOUT_ARGUS) {
      expect(within(without).getByText(step.text).closest("li")).not.toHaveAttribute(
        "aria-hidden",
        "true",
      );
    }
    expect(within(without).getByText(TOTALS.without.unit)).toBeInTheDocument();
    expect(within(withArgus).getByText(TOTALS.with.note)).toBeInTheDocument();
    expect(within(withArgus).getByText(ALSO_TONIGHT.text)).toBeInTheDocument();
    expect(without).toHaveTextContent("03:46");
    expect(withArgus).toHaveTextContent("03:07:34");
  });

  it("types out the whole log at once", () => {
    renderLanding();
    // The page collapses the spaces that align the log; the matcher must too.
    const collapse = (text: string) => text.replace(/\s+/g, " ");
    for (const line of LOG.slice(1)) {
      expect(screen.getByText(collapse(line.text))).toBeInTheDocument();
    }
    expect(screen.getByText(collapse(`$ ${LOG[0]?.text ?? ""}`))).toBeInTheDocument();
  });

  it("shows every number in its final value", () => {
    renderLanding();
    const numbers = screen.getByRole("region", { name: "Argus in numbers" });
    for (const fact of FACTS) {
      expect(within(numbers).getAllByText(fact.value.toLocaleString("en-US")).length).toBeGreaterThan(0);
    }
  });

  it("offers no replay: nothing moves", () => {
    renderLanding();
    expect(screen.queryByRole("button", { name: /replay the night/i })).toBeNull();
  });
});
