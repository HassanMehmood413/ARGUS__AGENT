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
import { Activity, CircleCheck, Hourglass, LoaderCircle, TriangleAlert, Waves } from "lucide-react";
import { AnimatePresence, motion, useInView } from "motion/react";

import { TextAnimate } from "@/components/magicui/text-animate";
import { useReducedMotion } from "@/lib/motion";
import { useMediaQuery } from "@/lib/useMediaQuery";
import { cn } from "@/lib/utils";

import { CLUSTER_APPS, CLUSTER_BEATS, CLUSTER_CARDS, CLUSTER_STORY, FAILING_APP, HEALTH_WORDS } from "../content";
import { LoopingPreview } from "../LoopingPreview";
import { stepOf, type AppHealth, type Beat } from "./story";

/** Its own chunk: three.js loads only where the scene is drawn. */
const ClusterScene = lazy(() => import("./ClusterScene"));

const POSTER = "/hero-cluster.webp";
const PREVIEW = "/hero-cluster-motion";
const DESKTOP = "(min-width: 1024px) and (hover: hover) and (pointer: fine)";
const BEAT_ORDER: readonly Beat[] = ["flowing", "failure", "waiting", "fixing", "fixed"];
const HOT_BEATS: ReadonlySet<Beat> = new Set(["failure", "waiting", "fixing"]);

function webglAvailable(): boolean {
  try {
    const canvas = document.createElement("canvas");
    return Boolean(canvas.getContext("webgl2", { failIfMajorPerformanceCaveat: true }));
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

function BeatIcon({ beat }: { beat: Beat }) {
  switch (beat) {
    case "flowing":
      return <Activity className="size-4" />;
    case "failure":
      return <TriangleAlert className="size-4" />;
    case "waiting":
      return <Hourglass className="size-4" />;
    case "fixing":
      return <LoaderCircle className="size-4 animate-spin" />;
    case "fixed":
      return <CircleCheck className="size-4" />;
  }
}

/** The live status card: its words animate in at every beat of the story. */
function StatusCard({ beat, animate }: { beat: Beat; animate: boolean }) {
  const hot = HOT_BEATS.has(beat);
  const words = CLUSTER_BEATS[beat];
  const index = BEAT_ORDER.indexOf(beat);
  return (
    <div
      className={cn(
        "w-[15.5rem] rounded-2xl border bg-white/95 p-3.5 transition-[border-color,box-shadow] duration-500",
        hot
          ? "border-orange-200 shadow-[0_14px_34px_-16px_rgba(234,88,12,0.55)]"
          : "border-border shadow-[0_14px_34px_-20px_rgba(12,10,9,0.35)]",
      )}
    >
      <div className="flex items-start gap-3">
        <span
          className={cn(
            "grid size-9 shrink-0 place-items-center rounded-xl transition-colors duration-500",
            hot ? "bg-signal-soft text-signal-ink ring-1 ring-orange-200" : "bg-foreground text-white",
          )}
        >
          <BeatIcon beat={beat} />
        </span>
        <div className="min-h-[2.6rem] min-w-0 flex-1">
          <AnimatePresence mode="wait" initial={false}>
            <motion.div
              key={beat}
              exit={{ opacity: 0, y: -6, filter: "blur(4px)", transition: { duration: 0.18 } }}
            >
              {animate ? (
                <>
                  <TextAnimate
                    as="span"
                    by="character"
                    animation="blurInUp"
                    duration={0.45}
                    startOnView={false}
                    accessible={false}
                    className={cn("block text-[15px] font-semibold tracking-tight", hot ? "text-signal-ink" : "text-foreground")}
                  >
                    {words.title}
                  </TextAnimate>
                  <TextAnimate
                    as="span"
                    by="word"
                    animation="fadeIn"
                    delay={0.2}
                    duration={0.35}
                    startOnView={false}
                    accessible={false}
                    className="mt-0.5 block text-xs text-muted-foreground"
                  >
                    {words.text}
                  </TextAnimate>
                </>
              ) : (
                <>
                  <span className="block text-[15px] font-semibold tracking-tight text-foreground">
                    {words.title}
                  </span>
                  <span className="mt-0.5 block text-xs text-muted-foreground">{words.text}</span>
                </>
              )}
            </motion.div>
          </AnimatePresence>
        </div>
      </div>
      {/* Where the story is: one dot per beat. */}
      <div className="mt-3 flex gap-1.5">
        {BEAT_ORDER.map((name, position) => (
          <span
            key={name}
            className={cn(
              "h-1 flex-1 rounded-full transition-colors duration-500",
              position < index ? "bg-foreground/70" : position === index ? (hot ? "bg-signal" : "bg-foreground") : "bg-border",
            )}
          />
        ))}
      </div>
    </div>
  );
}

/**
 * The hero's picture (the owner's request, after a reference of clusters around a
 * hub): customer traffic through the ingress to four apps, a pod of payments that
 * stops answering while its requests wait, and Argus restarting it before anyone is
 * paged. A light panel, its cards in the page's colours.
 *
 * The 3D scene is drawn on desktop with WebGL and pauses off-screen. The landing
 * page plays the recorded loop on touchscreens and when WebGL is unavailable.
 */
export function ClusterHero({
  className,
  showCaption = true,
  animatedFallback = false,
}: {
  className?: string;
  showCaption?: boolean;
  animatedFallback?: boolean;
}) {
  const reduced = useReducedMotion();
  const desktop = useMediaQuery(DESKTOP);
  const [webgl, setWebgl] = useState<boolean | null>(null);
  const [painted, setPainted] = useState(false);
  const [ready, setReady] = useState(false);
  const [failed, setFailed] = useState(false);
  const [previewFailed, setPreviewFailed] = useState(false);
  const [beat, setBeat] = useState<Beat>("flowing");
  const [health, setHealth] = useState<AppHealth>("healthy");
  const box = useRef<HTMLDivElement>(null);
  const onScreen = useInView(box, { amount: 0.15 });

  useEffect(() => {
    const frame = requestAnimationFrame(() => setPainted(true));
    return () => cancelAnimationFrame(frame);
  }, []);

  useEffect(() => {
    if (desktop && !reduced && onScreen && webgl === null) setWebgl(webglAvailable());
  }, [desktop, reduced, onScreen, webgl]);

  const canAnimate = !reduced && desktop && webgl === true && !failed;
  const animated = canAnimate && painted;
  const live = animated && ready;
  const needsPreview = !desktop || webgl === false || failed;
  const showPreview = animatedFallback && needsPreview && !reduced && painted && onScreen && !previewFailed;
  const onReady = useCallback(() => setReady(true), []);
  const onError = useCallback(() => setFailed(true), []);
  // The still picture shows a healthy cluster; the scene tells the story as it goes.
  const shownBeat: Beat = live ? beat : "flowing";
  const shownHealth: AppHealth = live ? health : "healthy";
  const step = stepOf(shownBeat);
  const troubled = HOT_BEATS.has(shownBeat);

  return (
    <figure className={cn("relative w-full", className)}>
      <div
        aria-hidden="true"
        className="absolute -inset-10 -z-10 bg-[radial-gradient(55%_55%_at_55%_45%,rgba(234,88,12,0.10),transparent_70%)]"
      />
      <div
        ref={box}
        className="relative aspect-[4/3] w-full overflow-clip rounded-3xl border-2 border-signal bg-[radial-gradient(120%_95%_at_50%_0%,#ffffff_0%,#fafaf9_58%,#f3f2f1_100%)] shadow-[0_30px_70px_-40px_rgba(234,88,12,0.5),inset_0_1px_0_rgba(255,255,255,0.9)]"
      >
        {/* The panel warms while payments is in trouble: the light of the failure. */}
        <div
          aria-hidden="true"
          data-scene-layer="warmth"
          className={cn(
            "pointer-events-none absolute inset-0 bg-[radial-gradient(45%_45%_at_24%_32%,rgba(234,88,12,0.16),transparent_70%)] transition-opacity duration-700",
            troubled ? "opacity-100" : "opacity-0",
          )}
        />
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
        {showPreview && (
          <LoopingPreview
            src={`${PREVIEW}.mp4`}
            className="absolute inset-0 h-full w-full object-cover"
            fallback={
              <img
                src={`${PREVIEW}.webp`}
                alt=""
                width={440}
                height={330}
                decoding="async"
                className="absolute inset-0 h-full w-full object-cover"
                onError={() => setPreviewFailed(true)}
              />
            }
          />
        )}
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
                  onBeat={setBeat}
                  onHealth={setHealth}
                  onReady={onReady}
                  onError={onError}
                />
              </Suspense>
            </StillOnError>
          </div>
        )}

        {/* The edges fade into the panel, so the dotted floor has no hard border. */}
        <div
          aria-hidden="true"
          data-scene-layer="vignette"
          className="pointer-events-none absolute inset-0 bg-[radial-gradient(80%_75%_at_50%_45%,transparent_58%,rgba(250,250,249,0.95)_100%)]"
        />

        {/* The live renderer drives these cards. The preview uses the captions below. */}
        <div
          aria-hidden="true"
          data-scene-layer="cards"
          className={cn("pointer-events-none absolute inset-0 hidden p-3", !showPreview && "sm:block")}
        >
          {/* Bottom left, in the floor's empty corner (the owner's choice): it hides
              no app, and payments and Argus work up on the left. */}
          <div className="absolute bottom-3 left-3">
            <StatusCard beat={shownBeat} animate={live} />
          </div>

          <div className="absolute top-[47%] left-3 -translate-y-1/2">
            <div className="flex items-center gap-2.5 rounded-xl border border-border bg-white/95 px-3 py-2 shadow-[0_12px_30px_-20px_rgba(12,10,9,0.35)]">
              <span className="grid size-7 shrink-0 place-items-center rounded-lg bg-muted text-foreground">
                <Waves className="size-4" />
              </span>
              <span className="min-w-0">
                <span className="block text-[12.5px] leading-tight font-semibold text-foreground">
                  {CLUSTER_CARDS.traffic.title}
                </span>
                <span className="block text-[11.5px] leading-tight text-muted-foreground">
                  {CLUSTER_CARDS.traffic.text}
                </span>
              </span>
            </div>
          </div>

          <div className="absolute right-3 bottom-3 w-48 rounded-xl border border-border bg-white/95 p-3 shadow-[0_12px_30px_-20px_rgba(12,10,9,0.35)]">
            <p className="text-[11.5px] font-semibold text-foreground">{CLUSTER_CARDS.status}</p>
            <ul className="mt-2 space-y-1.5">
              {CLUSTER_APPS.map((app) => {
                const state: AppHealth = app === FAILING_APP ? shownHealth : "healthy";
                const hot = state === "failing" || state === "restarting";
                return (
                  <li key={app} className="flex items-center gap-2 text-[11.5px]">
                    <span
                      className={cn(
                        "size-1.5 shrink-0 rounded-full",
                        hot ? "animate-pulse bg-signal" : "bg-foreground",
                        state === "recovered" && "ring-2 ring-orange-300",
                      )}
                    />
                    <span className="font-mono text-foreground/80">{app}</span>
                    <span
                      className={cn(
                        "ml-auto whitespace-nowrap",
                        hot
                          ? "text-signal-ink"
                          : state === "recovered"
                            ? "font-medium text-foreground"
                            : "text-muted-foreground",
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

      <figcaption className="mt-5" hidden={!showCaption}>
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
