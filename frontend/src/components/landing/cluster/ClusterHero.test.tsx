import { fireEvent, render, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { setReducedMotion } from "@/test/browser";

import { ClusterHero } from "./ClusterHero";

const viewport = vi.hoisted(() => ({ visible: false }));

vi.mock("motion/react", async (importOriginal) => ({
  ...await importOriginal<typeof import("motion/react")>(),
  useInView: () => viewport.visible,
}));

const VIDEO = 'video[src="/hero-cluster-motion.mp4"]';
const CLIP = 'img[src="/hero-cluster-motion.webp"]';
const POSTER = 'img[src="/hero-cluster.webp"]';

describe("the cluster animation on narrow screens", () => {
  beforeEach(() => {
    viewport.visible = true;
    setReducedMotion(false);
    vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue();
  });

  it("plays the rendered loop when the panel is in view and removes it offscreen", async () => {
    const { container, rerender } = render(<ClusterHero animatedFallback />);

    await waitFor(() => expect(container.querySelector(VIDEO)).toBeInTheDocument());
    expect(container.querySelector("canvas")).toBeNull();

    viewport.visible = false;
    rerender(<ClusterHero animatedFallback />);
    expect(container.querySelector(VIDEO)).toBeNull();
    expect(container.querySelector(POSTER)).toBeInTheDocument();
  });

  it("plays the animated image when autoplay is blocked and keeps the poster if loading fails", async () => {
    vi.mocked(HTMLMediaElement.prototype.play).mockRejectedValue(new DOMException("Autoplay is blocked", "NotAllowedError"));
    const { container } = render(<ClusterHero animatedFallback />);
    const image = await waitFor(() => {
      const clip = container.querySelector(CLIP);
      if (!clip) throw new Error("Animation is not in view yet");
      return clip;
    });

    fireEvent.error(image);
    expect(container.querySelector(CLIP)).toBeNull();
    expect(container.querySelector(POSTER)).toBeInTheDocument();
  });

  it("keeps a static poster when reduced motion is enabled", () => {
    setReducedMotion(true);
    const { container } = render(<ClusterHero animatedFallback />);
    expect(container.querySelector(VIDEO)).toBeNull();
    expect(container.querySelector(CLIP)).toBeNull();
    expect(container.querySelector(POSTER)).toBeInTheDocument();
  });
});
