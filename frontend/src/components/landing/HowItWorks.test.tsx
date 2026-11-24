import { act, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { setReducedMotion } from "@/test/browser";

import { PIPELINE } from "./content";
import { HowItWorks, STEP_MS } from "./HowItWorks";

/** An IntersectionObserver that says at once that everything is on screen. */
class EverythingOnScreen {
  constructor(private readonly report: IntersectionObserverCallback) {}
  observe(target: Element): void {
    const entry = { isIntersecting: true, intersectionRatio: 1, target };
    this.report([entry as unknown as IntersectionObserverEntry], this as unknown as IntersectionObserver);
  }
  unobserve(): void {}
  disconnect(): void {}
  takeRecords(): [] {
    return [];
  }
}

const litSteps = (container: HTMLElement) =>
  [...container.querySelectorAll("#how ol > li")].flatMap((li, index) =>
    li.hasAttribute("data-lit") ? [index] : [],
  );

describe("How it works (spec phase-5-landing, the owner's motion)", () => {
  const silent = window.IntersectionObserver;

  beforeEach(() => {
    setReducedMotion(false);
    window.IntersectionObserver = EverythingOnScreen as unknown as typeof IntersectionObserver;
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    window.IntersectionObserver = silent;
    setReducedMotion(false);
  });

  it("puts an arrow between each two steps", () => {
    const { container } = render(<HowItWorks />);
    expect(container.querySelectorAll("#how ol > li")).toHaveLength(PIPELINE.length);
    expect(container.querySelectorAll("[data-arrow]")).toHaveLength(PIPELINE.length - 1);
  });

  it("lights the steps one after another, round and round, while they are on screen", () => {
    const { container } = render(<HowItWorks />);

    const seen = [litSteps(container)];
    for (let tick = 0; tick < PIPELINE.length; tick += 1) {
      act(() => {
        vi.advanceTimersByTime(STEP_MS);
      });
      seen.push(litSteps(container));
    }

    expect(seen).toEqual([[0], [1], [2], [3], [4], [0]]);
  });

  it("draws every tile of the diagram with the orange border of a lit step, standing still", () => {
    const { container } = render(<HowItWorks />);
    const tiles = [...container.querySelectorAll("[data-tile]")];
    // Alertmanager, Argus, the model, you and Kubernetes.
    expect(tiles).toHaveLength(5);
    for (const tile of tiles) {
      expect(tile).toHaveClass("border-2", "border-signal");
    }
  });

  it("moves nothing with reduced motion: no lit step, the arrows stay", () => {
    setReducedMotion(true);
    const { container } = render(<HowItWorks />);

    act(() => {
      vi.advanceTimersByTime(STEP_MS * 3);
    });

    expect(litSteps(container)).toEqual([]);
    expect(container.querySelectorAll("[data-arrow]")).toHaveLength(PIPELINE.length - 1);
  });
});
