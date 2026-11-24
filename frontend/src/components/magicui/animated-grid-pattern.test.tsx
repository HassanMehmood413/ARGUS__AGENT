import { render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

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

const squaresIn = (container: HTMLElement) => [...container.querySelectorAll("svg svg rect")];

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
  });

  it("lights the squares it is asked for, each one exactly on a cell of the grid", () => {
    window.IntersectionObserver = intersection(true) as unknown as typeof IntersectionObserver;

    const { container } = render(<AnimatedGridPattern width={48} height={48} numSquares={6} />);

    const squares = squaresIn(container);
    expect(squares).toHaveLength(6);
    for (const square of squares) {
      const x = Number(square.getAttribute("x"));
      const y = Number(square.getAttribute("y"));
      expect((x - 1) % 48).toBe(0);
      expect((y - 1) % 48).toBe(0);
      expect(x).toBeLessThan(480);
      expect(y).toBeLessThan(240);
      expect(square).toHaveAttribute("width", "47");
    }
  });

  it("lights nothing while it is off screen, and keeps its grid", () => {
    window.IntersectionObserver = intersection(false) as unknown as typeof IntersectionObserver;

    const { container } = render(<AnimatedGridPattern width={48} height={48} numSquares={6} />);

    expect(squaresIn(container)).toHaveLength(0);
    expect(container.querySelector("pattern")).not.toBeNull();
  });

  it("stays still with reduced motion: the grid, and no squares", () => {
    setReducedMotion(true);
    window.IntersectionObserver = intersection(true) as unknown as typeof IntersectionObserver;

    const { container } = render(<AnimatedGridPattern width={48} height={48} numSquares={6} />);

    expect(squaresIn(container)).toHaveLength(0);
    expect(container.querySelector("pattern")).not.toBeNull();
  });
});
