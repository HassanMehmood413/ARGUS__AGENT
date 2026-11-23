import {
  Component,
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { AnimatePresence, motion, useInView } from "motion/react";

import { useReducedMotion } from "@/lib/motion";
import { cn } from "@/lib/utils";

import { OwlMark } from "@/components/OwlMark";

import { CLUSTER_NOTICE, CLUSTER_STORY } from "../content";

/** Its own chunk: three.js loads only where the scene is drawn. */
const ClusterScene = lazy(() => import("./ClusterScene"));

const POSTER = "/hero-cluster.webp";
const WIDE = "(min-width: 768px)";

function useWideScreen(): boolean {
  const [wide, setWide] = useState(() => window.matchMedia(WIDE).matches);
  useEffect(() => {
    const query = window.matchMedia(WIDE);
    const update = () => setWide(query.matches);
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);
  return wide;
}

/** If the scene's chunk cannot be loaded, the still picture simply stays. */
class StillOnError extends Component<{ onError: () => void; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch() {
    this.props.onError();
  }

  render() {
    return this.state.failed ? null : this.props.children;
  }
}

function webglAvailable(): boolean {
  try {
    const canvas = document.createElement("canvas");
    return Boolean(canvas.getContext("webgl2") ?? canvas.getContext("webgl"));
  } catch {
    return false;
  }
}

/**
 * The hero's picture: a Kubernetes cluster serving customers, a pod that stops
 * answering, and Argus restarting it before anyone is paged (the owner's request).
 *
 * The 3D scene (ClusterScene) is drawn only on wide screens with WebGL and without
 * reduced motion (steering design.md, 3D rules), after the first paint, and it is
 * paused while it is off-screen. Everywhere else the still picture stands in, with
 * the same four steps written out under it.
 */
export function ClusterHero({ className }: { className?: string }) {
  const reduced = useReducedMotion();
  const wide = useWideScreen();
  const [webgl] = useState(webglAvailable);
  const [painted, setPainted] = useState(false);
  const [ready, setReady] = useState(false);
  const [step, setStep] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  const onScreen = useInView(box, { amount: 0.15 });

  useEffect(() => {
    const frame = requestAnimationFrame(() => setPainted(true));
    return () => cancelAnimationFrame(frame);
  }, []);

  const [failed, setFailed] = useState(false);

  // Whether this browser gets the moving scene at all; the still picture otherwise.
  const canAnimate = !reduced && wide && webgl && !failed;
  const animated = canAnimate && painted;
  const live = animated && ready;
  const onReady = useCallback(() => setReady(true), []);
  const onError = useCallback(() => setFailed(true), []);
  const last = CLUSTER_STORY.length - 1;
  // The still picture shows the happy ending; the scene starts at the beginning.
  const shownStep = canAnimate ? step : last;

  return (
    <figure className={cn("relative w-full", className)}>
      <div
        aria-hidden="true"
        className="absolute -inset-10 -z-10 bg-[radial-gradient(55%_55%_at_55%_40%,rgba(234,88,12,0.10),transparent_70%)]"
      />
      <div
        ref={box}
        className="relative aspect-[6/5] w-full overflow-clip rounded-3xl border border-border bg-paper shadow-[0_30px_60px_-40px_rgba(12,10,9,0.35)]"
      >
        <img
          src={POSTER}
          alt=""
          width={1200}
          height={1000}
          decoding="async"
          className={cn(
            "absolute inset-0 h-full w-full object-cover transition-opacity duration-700",
            live ? "opacity-0" : "opacity-100",
          )}
        />
        {animated && (
          <div
            aria-hidden="true"
            className={cn(
              "absolute inset-0 transition-opacity duration-700",
              ready ? "opacity-100" : "opacity-0",
            )}
          >
            <StillOnError onError={onError}>
              <Suspense fallback={null}>
                <ClusterScene
                  running={onScreen}
                  onStep={setStep}
                  onReady={onReady}
                  onError={onError}
                />
              </Suspense>
            </StillOnError>
          </div>
        )}

        {/* The message Argus sends when it is done: small, so it never hides the scene,
            and left out on a phone, where it would cover the picture. */}
        <div
          aria-hidden="true"
          className="absolute top-3 right-3 hidden w-[min(19rem,calc(100%-1.5rem))] sm:block"
        >
          <AnimatePresence>
            {shownStep === last && (!canAnimate || live) && (
              <motion.div
                key="notice"
                initial={live ? { opacity: 0, y: -10, scale: 0.97 } : false}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, y: -6, transition: { duration: 0.25 } }}
                transition={{ type: "spring", stiffness: 320, damping: 28 }}
                className="flex items-center gap-3 rounded-2xl border border-border bg-white/95 px-3 py-2.5 shadow-[0_1px_2px_rgba(12,10,9,0.05),0_12px_28px_-16px_rgba(12,10,9,0.3)] backdrop-blur-sm"
              >
                <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-foreground text-white">
                  <OwlMark eyes="#fb923c" className="size-4" />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-[13px] font-semibold text-foreground">
                    {CLUSTER_NOTICE.title}
                  </span>
                  <span className="block text-xs text-muted-foreground">{CLUSTER_NOTICE.text}</span>
                </span>
                <span className="self-start text-[11px] text-faint">{CLUSTER_NOTICE.time}</span>
              </motion.div>
            )}
          </AnimatePresence>
        </div>
      </div>

      <figcaption className="mt-5">
        <ol className="grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-4">
          {CLUSTER_STORY.map((item, index) => {
            const lit = !canAnimate || index === shownStep;
            return (
              <li key={item.title} className="flex gap-2.5">
                <span
                  className={cn(
                    "mt-0.5 font-mono text-xs transition-colors duration-300",
                    lit ? "text-signal-ink" : "text-faint",
                  )}
                >
                  0{index + 1}
                </span>
                <span
                  className={cn(
                    "text-sm leading-snug transition-colors duration-300",
                    lit ? "font-medium text-foreground" : "text-muted-foreground",
                  )}
                >
                  {item.title}
                </span>
              </li>
            );
          })}
        </ol>
        <p className="mt-3 min-h-[1.5rem] text-sm text-muted-foreground">
          {canAnimate
            ? CLUSTER_STORY[shownStep]?.text
            : "Argus keeps the traffic flowing: no one is paged for a pod that stops answering."}
        </p>
      </figcaption>
    </figure>
  );
}
