import { act, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { setReducedMotion } from "@/test/browser";

import { AnimatedGridPattern } from "./animated-grid-pattern";

/** An IntersectionObserver that says at once whether the element is on screen. */
function intersection(onScreen: boolean) {
  return class {
    constructor(private readonly report: IntersectionObserverCallback) {}
    observe(target: Element): void {
      const entry = { isIntersecting: onScreen, intersectionRatio: onScreen ? 1 : 0, target };
      this.report([entry as unknown as IntersectionObserverEntry], this as unknown as IntersectionObserver);
    }
    unobserve(): void {}
    disconnect(): void {}
    takeRecords(): [] {
      return [];
    }
  };
}

/** A ResizeObserver that reports a 480 x 240 box: 10 x 5 cells of 48 pixels. */
class Box480x240 {
  constructor(private readonly report: ResizeObserverCallback) {}
  observe(target: Element): void {
    const entry = { target, contentRect: { width: 480, height: 240 } };
    this.report([entry as unknown as ResizeObserverEntry], this as unknown as ResizeObserver);
  }
  unobserve(): void {}
  disconnect(): void {}
}

const squaresIn = (container: HTMLElement) => [...container.querySelectorAll<HTMLElement>("[data-square]")];

/** Where a square sits, in pixels from the pattern's top left corner. */
const placeOf = (square: HTMLElement) => ({
  left: Number.parseFloat(square.style.left),
  top: Number.parseFloat(square.style.top),
});

/** Math.random, with the same numbers on every run (mulberry32). */
function seededRandom(seed: number): () => number {
  let state = seed;
  return () => {
    state = (state + 0x6d2b79f5) | 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Squares may light up in the left half only. */
const leftHalf = (x: number) => (x < 0.5 ? 1 : 0);

describe("The animated grid behind the hero", () => {
  const silent = { intersection: window.IntersectionObserver, resize: window.ResizeObserver };

  beforeEach(() => {
    setReducedMotion(false);
    window.ResizeObserver = Box480x240 as unknown as typeof ResizeObserver;
  });

  afterEach(() => {
    window.IntersectionObserver = silent.intersection;
    window.ResizeObserver = silent.resize;
    setReducedMotion(false);
    vi.restoreAllMocks();
  });

  it("lights squares only where it is told they can be seen", () => {
    window.IntersectionObserver = intersection(true) as unknown as typeof IntersectionObserver;
    vi.spyOn(Math, "random").mockImplementation(seededRandom(20261124));

    const { container } = render(
      <AnimatedGridPattern width={48} height={48} numSquares={12} weight={leftHalf} />,
    );

    const columns = squaresIn(container).map((square) => placeOf(square).left / 48);
    expect(columns).toHaveLength(12);
    // The box is 10 cells wide: the left half is columns 0 to 4.
    expect(Math.max(...columns)).toBeLessThanOrEqual(4);
    expect(new Set(columns).size).toBeGreaterThan(1);
  });

  it("lights the squares it is asked for, each one exactly on a cell of the grid", () => {
    window.IntersectionObserver = intersection(true) as unknown as typeof IntersectionObserver;

    const { container } = render(<AnimatedGridPattern width={48} height={48} numSquares={6} />);

    const squares = squaresIn(container);
    expect(squares).toHaveLength(6);
    for (const square of squares) {
      // Inside a cell: one pixel in from its lines (the pattern starts at -1, -1).
      const { left, top } = placeOf(square);
      expect(left % 48).toBe(0);
      expect(top % 48).toBe(0);
      expect(left).toBeLessThan(480);
      expect(top).toBeLessThan(240);
      expect(square.style.width).toBe("47px");
    }
  });

  it("lights nothing while it is off screen, and keeps its grid", () => {
    window.IntersectionObserver = intersection(false) as unknown as typeof IntersectionObserver;

    const { container } = render(<AnimatedGridPattern width={48} height={48} numSquares={6} />);

    expect(squaresIn(container)).toHaveLength(0);
    expect(container.querySelector("pattern")).not.toBeNull();
  });

  it("lights nothing while its tab is in the background, and starts again when it is back", () => {
    window.IntersectionObserver = intersection(true) as unknown as typeof IntersectionObserver;
    const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");

    const { container } = render(<AnimatedGridPattern width={48} height={48} numSquares={6} />);
    expect(squaresIn(container)).toHaveLength(0);

    visibility.mockReturnValue("visible");
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(squaresIn(container)).toHaveLength(6);
  });

  it("stays still with reduced motion: the grid, and no squares", () => {
    setReducedMotion(true);
    window.IntersectionObserver = intersection(true) as unknown as typeof IntersectionObserver;

    const { container } = render(<AnimatedGridPattern width={48} height={48} numSquares={6} />);

    expect(squaresIn(container)).toHaveLength(0);
    expect(container.querySelector("pattern")).not.toBeNull();
  });
});
