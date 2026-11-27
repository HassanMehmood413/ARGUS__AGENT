import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";

import {
  CLUSTER_APPS,
  CLUSTER_BEATS,
  CLUSTER_CARDS,
  CLUSTER_STORY,
  ESCALATED,
  FACTS,
  FAILURES,
  LOG,
  MEANWHILE,
  PARTIES,
  PITCH,
  WITH_ARGUS,
  WITHOUT_ARGUS,
  YOUR_PART,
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

  it("places the private installer before the final call to action and footer", () => {
    const { container } = renderLanding();
    const connect = screen.getByRole("region", { name: /Give your cluster/ });
    const cta = screen.getByRole("region", { name: /Let Argus take/ });
    expect(connect.nextElementSibling).toBe(cta);
    expect(container.querySelector("main")?.lastElementChild).toBe(cta);
    expect(container.querySelector("main")?.nextElementSibling?.tagName).toBe("FOOTER");
    for (const name of ["OpenAI", "OpenRouter", "Claude", "Gemini", "Grok"]) {
      expect(within(connect).getByRole("radio", { name })).toBeInTheDocument();
    }
    for (const link of screen.getAllByRole("link", { name: "Connect your cluster" })) {
      expect(link).toHaveAttribute("href", "#connect");
    }
  });

  it("leads to the dashboard from its navigation, its hero and its end", () => {
    renderLanding();
    const links = screen.getAllByRole("link", { name: /open the dashboard/i });
    expect(links).toHaveLength(3);
    for (const link of links) expect(link).toHaveAttribute("href", "/dashboard");
  });

  it("names the failures it knows as Kubernetes does, in the hero", () => {
    renderLanding();
    const hero = screen.getByRole("region", { name: /^your cluster breaks at 3\sam\./i });
    for (const failure of FAILURES) {
      expect(within(hero).getByText(failure)).toBeVisible();
    }
  });

  it("includes the GIF cards when no desktop media query matches", () => {
    const { container } = renderLanding();
    expect(container.querySelectorAll("#top [data-landing-gif]")).toHaveLength(4);
    expect(container.querySelectorAll("#problem [data-landing-gif]")).toHaveLength(4);
    expect(container.querySelectorAll("#connect [data-landing-gif]")).toHaveLength(2);
    expect(screen.getByText("Pods purring")).toBeInTheDocument();
  });

  it("tells the cluster's story in four steps, with a still picture where 3D is not drawn", () => {
    renderLanding();
    // jsdom has no WebGL: the hero shows its still picture, as such a browser would.
    const story = screen.getByRole("figure");
    expect(story.querySelector("canvas")).toBeNull();
    expect(story.querySelector("img")).toHaveAttribute("src", "/hero-cluster.webp");
    for (const step of CLUSTER_STORY) {
      expect(within(story).getByText(step.title)).toBeVisible();
    }
    // The still picture shows a healthy cluster: its cards say so.
    expect(within(story).getByText(CLUSTER_BEATS.flowing.title)).toBeInTheDocument();
    expect(within(story).getByText(CLUSTER_CARDS.traffic.title)).toBeInTheDocument();
    expect(within(story).getByText(CLUSTER_CARDS.status)).toBeInTheDocument();
    for (const app of CLUSTER_APPS) {
      expect(within(story).getByText(app)).toBeInTheDocument();
    }
    expect(within(story).getAllByText("Healthy")).toHaveLength(CLUSTER_APPS.length);
    expect(within(story).queryByText(CLUSTER_BEATS.failure.title)).toBeNull();
  });

  it("shows the problem: the same incident by hand and with Argus", () => {
    renderLanding();
    expect(
      screen.getByRole("heading", { level: 2, name: /known problems with known fixes/i }),
    ).toBeVisible();
    const without = screen.getByRole("article", { name: "Without Argus" });
    const withArgus = screen.getByRole("article", { name: "With Argus" });
    // The steps, not the clock, which shows the time spent up to the latest one.
    for (const step of WITHOUT_ARGUS) {
      expect(within(within(without).getByRole("list")).getByText(step.at)).toBeInTheDocument();
    }
    for (const step of WITH_ARGUS) {
      expect(within(within(withArgus).getByRole("list")).getByText(step.at)).toBeInTheDocument();
    }
    expect(within(without).getByText("$ kubectl get pods -n crypt")).toBeInTheDocument();
  });

  it("shows who Argus works with, each with its steps of the pipeline", () => {
    renderLanding();
    const diagram = screen.getByRole("img", { name: /alertmanager calls argus/i });
    for (const party of Object.values(PARTIES)) {
      expect(within(diagram).getByText(party.title)).toBeInTheDocument();
    }
    expect(within(diagram).getByText("04 Fix · 05 Verify")).toBeInTheDocument();
  });

  it("uses no em dashes (the owner's rule)", () => {
    const { container } = renderLanding();
    expect(container.textContent).not.toContain("—");
  });

  it("explains how Argus talks: what it did, when it asks, how it answers, when it cannot help", () => {
    renderLanding();
    const section = screen.getByRole("region", { name: /a colleague on telegram or slack/i });
    const points = [/tells you what it did/i, /asks before anything major/i, /same thread/i, /cannot help/i];
    for (const name of points) {
      expect(within(section).getByRole("heading", { level: 3, name })).toBeVisible();
    }
    expect(within(section).getByText(ESCALATED.text)).toBeInTheDocument();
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

  it("plays the comparison again by itself: there is no replay button", () => {
    renderLanding();
    expect(screen.queryByRole("button", { name: /again|replay/i })).toBeNull();
  });
});

describe("The landing page with reduced motion (Property 1)", () => {
  beforeEach(() => setReducedMotion(true));

  it("shows the still picture of the cluster and every step of its story", () => {
    renderLanding();
    const story = screen.getByRole("figure");
    expect(story.querySelector("canvas")).toBeNull();
    for (const step of CLUSTER_STORY) {
      expect(within(story).getByText(step.title)).toBeVisible();
    }
  });

  it("shows both sides in full, with their final clocks and what they cost you", () => {
    renderLanding();
    const without = screen.getByRole("article", { name: "Without Argus" });
    const withArgus = screen.getByRole("article", { name: "With Argus" });
    for (const step of WITHOUT_ARGUS) {
      expect(within(without).getByText(step.text).closest("li")).not.toHaveAttribute(
        "aria-hidden",
        "true",
      );
    }
    expect(within(without).getByText(YOUR_PART.without.share)).toBeInTheDocument();
    expect(within(withArgus).getByText(YOUR_PART.with.share)).toBeInTheDocument();
    expect(within(withArgus).getByText(MEANWHILE.text)).toBeInTheDocument();
    expect(without).toHaveTextContent(/time spent\s*39\s*min/);
    expect(withArgus).toHaveTextContent(/time spent\s*34\s*s/);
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

  it("has no replay button either: nothing moves", () => {
    renderLanding();
    expect(screen.queryByRole("button", { name: /again|replay/i })).toBeNull();
  });
});
