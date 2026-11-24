/*
 * Magic UI: Animated Grid Pattern (https://magicui.design/docs/components/animated-grid-pattern).
 * MIT License, see LICENSE.md in this folder.
 *
 * Changed here:
 * - The squares are small HTML boxes whose fade the browser runs on the GPU: one
 *   keyframed opacity animation each (in, held, out), so a frame costs no script
 *   and no repaint. (The original animates SVG rects with a repeat delay, which
 *   runs in script and repaints the whole pattern on every frame.) The grid lines
 *   stay one still SVG, painted once.
 * - It keeps moving, evenly: each square starts at a random point of its cycle and
 *   pauses a random moment between cycles, so squares keep coming and going. (The
 *   original starts them all within a few seconds, so they light up and go out
 *   together, in waves with empty moments between them.)
 * - `weight` says where squares may light up, so none is wasted where a mask
 *   hides it.
 * - No squares for a visitor who asked for reduced motion (the grid stays, still),
 *   and none while the pattern is off screen or its tab is in the background; when
 *   they come back, they start at new random moments (else they would all light up
 *   together).
 */
import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  useSyncExternalStore,
  type ComponentPropsWithoutRef,
} from "react";
import { motion, useInView } from "motion/react";

import { useReducedMotion } from "@/lib/motion";
import { cn } from "@/lib/utils";

export interface AnimatedGridPatternProps extends ComponentPropsWithoutRef<"div"> {
  width?: number;
  height?: number;
  x?: number;
  y?: number;
  strokeDasharray?: number;
  numSquares?: number;
  maxOpacity?: number;
  /** Seconds a square takes to light up, and again to go out. */
  duration?: number;
  /** Seconds a square stays lit. */
  repeatDelay?: number;
  /**
   * How likely a square lights up at a cell, from 0 (never) to 1, given the cell's
   * centre as fractions (0 to 1) of the pattern's width and height. Pass a function
   * defined outside the component: a new one on every render places every square
   * again.
   */
  weight?: (x: number, y: number) => number;
}

type Square = {
  id: number;
  pos: [number, number];
  iteration: number;
  /** Seconds before it starts to light up. */
  delay: number;
};

/** Cells tried for a square before the last one is taken, whatever its weight. */
const TRIES = 16;

function subscribeToVisibility(onChange: () => void): () => void {
  document.addEventListener("visibilitychange", onChange);
  return () => document.removeEventListener("visibilitychange", onChange);
}

/** Whether the page is shown: a tab in the background draws no frames. */
function usePageShown(): boolean {
  return useSyncExternalStore(
    subscribeToVisibility,
    () => document.visibilityState !== "hidden",
    () => true,
  );
}

export function AnimatedGridPattern({
  width = 40,
  height = 40,
  x = -1,
  y = -1,
  strokeDasharray = 0,
  numSquares = 50,
  className,
  maxOpacity = 0.5,
  duration = 4,
  repeatDelay = 0.5,
  weight,
  ...props
}: AnimatedGridPatternProps) {
  const id = useId();
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [dimensions, setDimensions] = useState({ width: 0, height: 0 });
  const [squares, setSquares] = useState<Square[]>([]);
  const reduced = useReducedMotion();
  const onScreen = useInView(containerRef);
  const shown = usePageShown();
  // Squares light up only while someone can see them. Each time they start again
  // (scrolled back, or back from another tab) they get new random moments: the
  // ones they had would all finish at once and light up together, in a wave.
  const running = !reduced && onScreen && shown;
  /** One square's whole cycle: in, held, out. */
  const cycle = duration * 2 + repeatDelay;
  /** Where in its cycle a square is fully lit, and where it starts to go out. */
  const lit = duration / cycle;
  const fading = (duration + repeatDelay) / cycle;

  const getPos = useCallback((): [number, number] => {
    const columns = Math.max(1, Math.floor(dimensions.width / width));
    const rows = Math.max(1, Math.floor(dimensions.height / height));
    let cell: [number, number] = [0, 0];
    for (let attempt = 0; attempt < TRIES; attempt += 1) {
      cell = [Math.floor(Math.random() * columns), Math.floor(Math.random() * rows)];
      if (!weight || Math.random() < weight((cell[0] + 0.5) / columns, (cell[1] + 0.5) / rows)) {
        break;
      }
    }
    return cell;
  }, [dimensions.height, dimensions.width, height, width, weight]);

  const generateSquares = useCallback(
    (count: number) =>
      Array.from({ length: count }, (_, i) => ({
        id: i,
        pos: getPos(),
        iteration: 0,
        // Anywhere in its cycle, so the squares never light up together.
        delay: Math.random() * cycle,
      })),
    [getPos, cycle],
  );

  const updateSquarePosition = useCallback(
    (squareId: number) => {
      setSquares((currentSquares) => {
        const current = currentSquares[squareId];
        if (!current || current.id !== squareId) return currentSquares;

        const nextSquares = currentSquares.slice();
        nextSquares[squareId] = {
          ...current,
          pos: getPos(),
          iteration: current.iteration + 1,
          // A different short pause each time keeps them apart.
          delay: Math.random() * repeatDelay,
        };
        return nextSquares;
      });
    },
    [getPos, repeatDelay],
  );

  useEffect(() => {
    if (!running) {
      // Gone, so that coming back mounts new squares, never the old ones again.
      setSquares([]);
    } else if (dimensions.width && dimensions.height) {
      setSquares(generateSquares(numSquares));
    }
  }, [running, dimensions.width, dimensions.height, generateSquares, numSquares]);

  useEffect(() => {
    const element = containerRef.current;
    if (!element) return;

    const resizeObserver = new ResizeObserver((entries) => {
      for (const entry of entries) {
        setDimensions((currentDimensions) => {
          const nextWidth = entry.contentRect.width;
          const nextHeight = entry.contentRect.height;
          if (currentDimensions.width === nextWidth && currentDimensions.height === nextHeight) {
            return currentDimensions;
          }
          return { width: nextWidth, height: nextHeight };
        });
      }
    });
    resizeObserver.observe(element);
    return () => resizeObserver.disconnect();
  }, []);

  return (
    <div
      ref={containerRef}
      aria-hidden="true"
      className={cn(
        "pointer-events-none absolute inset-0 overflow-hidden fill-gray-400/30 stroke-gray-400/30",
        className,
      )}
      {...props}
    >
      <svg className="absolute inset-0 h-full w-full">
        <defs>
          <pattern id={id} width={width} height={height} patternUnits="userSpaceOnUse" x={x} y={y}>
            <path d={`M.5 ${height}V.5H${width}`} fill="none" strokeDasharray={strokeDasharray} />
          </pattern>
        </defs>
        <rect width="100%" height="100%" fill={`url(#${id})`} />
      </svg>
      {running &&
        squares.map(({ pos: [squareX, squareY], id: squareId, iteration, delay }) => (
          <motion.div
            key={`${squareId}-${iteration}`}
            data-square=""
            className="absolute bg-current"
            style={{
              left: squareX * width + x + 1,
              top: squareY * height + y + 1,
              width: width - 1,
              height: height - 1,
            }}
            initial={{ opacity: 0 }}
            animate={{ opacity: [0, maxOpacity, maxOpacity, 0] }}
            transition={{ duration: cycle, times: [0, lit, fading, 1], ease: "easeInOut", delay }}
            onAnimationComplete={() => updateSquarePosition(squareId)}
          />
        ))}
    </div>
  );
}
