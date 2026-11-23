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
import { CircleCheck, LoaderCircle, TriangleAlert, Waves } from "lucide-react";
import { AnimatePresence, motion, useInView } from "motion/react";

import { useReducedMotion } from "@/lib/motion";
import { cn } from "@/lib/utils";

import { CLUSTER_APPS, CLUSTER_CARDS, CLUSTER_STORY, FAILING_APP, HEALTH_WORDS } from "../content";
import type { AppHealth } from "./story";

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

function webglAvailable(): boolean {
  try {
    const canvas = document.createElement("canvas");
    return Boolean(canvas.getContext("webgl2") ?? canvas.getContext("webgl"));
  } catch {
    return false;
  }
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

/** A card over the scene, in the scene's colours: ink, white, and orange when it matters. */
function SceneCard({
  icon,
  title,
  text,
  hot = false,
  className,
}: {
  icon: ReactNode;
  title: string;
  text: string;
  hot?: boolean;
  className?: string;
}) {
  return (
    <div
      className={cn(
        "flex items-center gap-2.5 rounded-xl border bg-[#1c1917]/85 px-3 py-2 backdrop-blur-sm",
        hot
          ? "border-orange-500/45 shadow-[0_0_28px_-8px_rgba(234,88,12,0.75)]"
          : "border-white/12 shadow-[0_12px_30px_-18px_rgba(0,0,0,0.8)]",
        className,
      )}
    >
      <span
        className={cn(
          "grid size-7 shrink-0 place-items-center rounded-lg",
          hot ? "bg-orange-500/15 text-orange-400" : "bg-white/8 text-white",
        )}
      >
        {icon}
      </span>
      <span className="min-w-0">
        <span className="block text-[12.5px] leading-tight font-semibold text-white">{title}</span>
        <span className="block text-[11.5px] leading-tight text-stone-400">{text}</span>
      </span>
    </div>
  );
}

const appear = {
  initial: { opacity: 0, y: -6, scale: 0.97 },
  animate: { opacity: 1, y: 0, scale: 1 },
  exit: { opacity: 0, y: -4, transition: { duration: 0.2 } },
  transition: { type: "spring" as const, stiffness: 320, damping: 28 },
};

/**
 * The hero's picture (the owner's request, after a reference of glowing clusters
 * around a hub): customer traffic through the ingress to four apps, a pod of
 * payments that stops answering, and Argus restarting it before anyone is paged.
 *
 * The 3D scene (scene.ts) is drawn only on wide screens with WebGL and without
 * reduced motion (steering design.md, 3D rules), after the first paint, and paused
 * while off-screen. Everywhere else the still picture stands in. The cards are HTML
 * over the scene, following the same story.
 */
export function ClusterHero({ className }: { className?: string }) {
  const reduced = useReducedMotion();
  const wide = useWideScreen();
  const [webgl] = useState(webglAvailable);
  const [painted, setPainted] = useState(false);
  const [ready, setReady] = useState(false);
  const [failed, setFailed] = useState(false);
  const [step, setStep] = useState(0);
  const [health, setHealth] = useState<AppHealth>("healthy");
  const box = useRef<HTMLDivElement>(null);
  const onScreen = useInView(box, { amount: 0.15 });

  useEffect(() => {
    const frame = requestAnimationFrame(() => setPainted(true));
    return () => cancelAnimationFrame(frame);
  }, []);

  // Whether this browser gets the moving scene at all; the still picture otherwise.
  const canAnimate = !reduced && wide && webgl && !failed;
  const animated = canAnimate && painted;
  const live = animated && ready;
  const onReady = useCallback(() => setReady(true), []);
  const onError = useCallback(() => setFailed(true), []);
  // The still picture shows a healthy cluster; the scene tells the story as it goes.
  const shown: AppHealth = live ? health : "healthy";

  return (
    <figure className={cn("relative w-full", className)}>
      <div
        aria-hidden="true"
        className="absolute -inset-10 -z-10 bg-[radial-gradient(55%_55%_at_55%_45%,rgba(234,88,12,0.14),transparent_70%)]"
      />
      <div
        ref={box}
        className="relative aspect-[4/3] w-full overflow-clip rounded-3xl border border-stone-800 bg-[#0c0a09] shadow-[0_40px_80px_-40px_rgba(12,10,9,0.75)]"
      >
        <img
          src={POSTER}
          alt=""
          width={1200}
          height={900}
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
                  onHealth={setHealth}
                  onReady={onReady}
                  onError={onError}
                />
              </Suspense>
            </StillOnError>
          </div>
        )}

        {/* The edges fade into the ink, so the floor's grid has no hard border. */}
        <div
          aria-hidden="true"
          data-scene-layer="vignette"
          className="pointer-events-none absolute inset-0 bg-[radial-gradient(75%_70%_at_50%_48%,transparent_55%,rgba(12,10,9,0.9)_100%)]"
        />

        {/* The cards follow the story; on a phone the captions below tell it instead. */}
        <div
          aria-hidden="true"
          data-scene-layer="cards"
          className="pointer-events-none absolute inset-0 hidden p-3 sm:block"
        >
          <div className="absolute top-[44%] left-3 -translate-y-1/2">
            <SceneCard
              icon={<Waves className="size-4" />}
              title={CLUSTER_CARDS.traffic.title}
              text={CLUSTER_CARDS.traffic.text}
            />
          </div>

          <div className="absolute top-3 left-3">
            <AnimatePresence>
              {(shown === "failing" || shown === "restarting") && (
                <motion.div key="failure" {...appear}>
                  <SceneCard
                    hot
                    icon={<TriangleAlert className="size-4" />}
                    title={CLUSTER_CARDS.failure.title}
                    text={CLUSTER_CARDS.failure.text}
                  />
                </motion.div>
              )}
            </AnimatePresence>
          </div>

          <div className="absolute top-3 right-3">
            <AnimatePresence mode="wait">
              {shown === "restarting" ? (
                <motion.div key="recovery" {...appear}>
                  <SceneCard
                    hot
                    icon={<LoaderCircle className="size-4 animate-spin" />}
                    title={CLUSTER_CARDS.recovery.title}
                    text={CLUSTER_CARDS.recovery.text}
                  />
                </motion.div>
              ) : shown === "healthy" || shown === "recovered" ? (
                <motion.div key={shown} {...appear}>
                  <SceneCard
                    icon={<CircleCheck className="size-4" />}
                    title={shown === "recovered" ? CLUSTER_CARDS.recovered.title : CLUSTER_CARDS.healthy.title}
                    text={shown === "recovered" ? CLUSTER_CARDS.recovered.text : CLUSTER_CARDS.healthy.text}
                  />
                </motion.div>
              ) : null}
            </AnimatePresence>
          </div>

          <div className="absolute right-3 bottom-3 w-48 rounded-xl border border-white/12 bg-[#1c1917]/85 p-3 backdrop-blur-sm">
            <p className="text-[11.5px] font-semibold text-white">{CLUSTER_CARDS.status}</p>
            <ul className="mt-2 space-y-1.5">
              {CLUSTER_APPS.map((app) => {
                const state: AppHealth = app === FAILING_APP ? shown : "healthy";
                const hot = state === "failing" || state === "restarting";
                return (
                  <li key={app} className="flex items-center gap-2 text-[11.5px]">
                    <span
                      className={cn(
                        "size-1.5 shrink-0 rounded-full",
                        hot ? "animate-pulse bg-orange-400" : "bg-white",
                        state === "recovered" && "ring-2 ring-orange-400/50",
                      )}
                    />
                    <span className="font-mono text-stone-300">{app}</span>
                    <span
                      className={cn(
                        "ml-auto whitespace-nowrap",
                        hot ? "text-orange-400" : state === "recovered" ? "font-medium text-white" : "text-stone-400",
                      )}
                    >
                      {HEALTH_WORDS[state]}
                    </span>
                  </li>
                );
              })}
            </ul>
          </div>
        </div>
      </div>

      <figcaption className="mt-5">
        <ol className="grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-4">
          {CLUSTER_STORY.map((item, index) => {
            const lit = !canAnimate || index === step;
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
            ? CLUSTER_STORY[step]?.text
            : "Argus keeps the traffic flowing: no one is paged for a pod that stops answering."}
        </p>
      </figcaption>
    </figure>
  );
}
