import { act, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { setReducedMotion } from "@/test/browser";

import { CARD_MS, TelegramSection } from "./TelegramSection";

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

const cardsOf = (container: HTMLElement) => [...container.querySelectorAll("#telegram ul > li")];

/** The cards whose orange outline shows, by their place in the list. */
const outlined = (container: HTMLElement) =>
  cardsOf(container).flatMap((card, index) =>
    card.querySelector("[data-outline]")?.classList.contains("opacity-100") ? [index] : [],
  );

describe("Telegram and Slack (spec phase-5-landing, the owner's motion)", () => {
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

  it("reads clockwise in two columns", () => {
    const { container } = render(<TelegramSection />);
    const cards = cardsOf(container);
    expect(cards).toHaveLength(4);
    // The third card sits under the second, the fourth to its left.
    expect(cards[2]).toHaveClass("md:col-start-2", "md:row-start-2");
    expect(cards[3]).toHaveClass("md:col-start-1", "md:row-start-2");
  });

  it("gives only the card whose turn it is the orange border, one after another", () => {
    const { container } = render(<TelegramSection />);

    const seen = [outlined(container)];
    for (let turn = 0; turn < 4; turn += 1) {
      act(() => {
        vi.advanceTimersByTime(CARD_MS);
      });
      seen.push(outlined(container));
    }

    expect(seen).toEqual([[0], [1], [2], [3], [0]]);
  });

  it("keeps every card's orange border, still, with reduced motion", () => {
    setReducedMotion(true);
    const { container } = render(<TelegramSection />);

    act(() => {
      vi.advanceTimersByTime(CARD_MS * 2);
    });

    expect(outlined(container)).toEqual([0, 1, 2, 3]);
    expect(container.querySelector("[data-lit]")).toBeNull();
  });
});
