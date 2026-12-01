/**
 * Stand-ins for the browser features jsdom does not have, which the landing page's
 * Magic UI components use (spec phase-5-landing, Testing Strategy):
 *
 * - matchMedia, so a test can ask for reduced motion (setReducedMotion);
 * - IntersectionObserver, which never reports anything: nothing scrolls in jsdom;
 * - ResizeObserver, which never reports anything;
 * - media playback, which resolves without decoding a video;
 * - a canvas without a WebGL context, as in a browser that cannot draw 3D: the
 *   hero then shows its still picture, as it does on such a browser.
 *
 * Plain assignments, not vi.stubGlobal: they stay for every test.
 */

let reducedMotion = false;

/** What `prefers-reduced-motion: reduce` answers from now on. */
export function setReducedMotion(value: boolean): void {
  reducedMotion = value;
}

window.matchMedia = (query: string): MediaQueryList =>
  ({
    matches: query.includes("prefers-reduced-motion") ? reducedMotion : false,
    media: query,
    onchange: null,
    addEventListener: () => {},
    removeEventListener: () => {},
    addListener: () => {},
    removeListener: () => {},
    dispatchEvent: () => false,
  }) as MediaQueryList;

class SilentObserver {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
  takeRecords(): [] {
    return [];
  }
}

window.IntersectionObserver = SilentObserver as unknown as typeof IntersectionObserver;
window.ResizeObserver = SilentObserver as unknown as typeof ResizeObserver;
HTMLCanvasElement.prototype.getContext = (() => null) as typeof HTMLCanvasElement.prototype.getContext;
HTMLMediaElement.prototype.play = () => Promise.resolve();
