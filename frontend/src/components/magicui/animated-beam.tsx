/*
 * Magic UI: Animated Beam (https://magicui.design/docs/components/animated-beam).
 * MIT License, see LICENSE.md in this folder.
 *
 * Changed here: the light travels along the beam itself, from one end to the other,
 * with an ease-in-out unless `ease` says otherwise (the original sweeps it across the
 * whole container, so a short beam only flashes); with reduced motion it does not
 * travel (the path stays);
 * `active={false}` holds the light back until the page says go, so a diagram can
 * start when it is seen; `lightWidth` lets the light be wider than its path, so it
 * reads at a glance; "use client" is removed.
 */
import { useEffect, useId, useState, type FC, type RefObject } from "react";
import { motion } from "motion/react";

import { useReducedMotion } from "@/lib/motion";
import { cn } from "@/lib/utils";

export interface AnimatedBeamProps {
  className?: string;
  containerRef: RefObject<HTMLElement | null>; // Container ref
  fromRef: RefObject<HTMLElement | null>;
  toRef: RefObject<HTMLElement | null>;
  curvature?: number;
  reverse?: boolean;
  pathColor?: string;
  pathWidth?: number;
  /** The travelling light's width; the path's width when not given. */
  lightWidth?: number;
  /** How the light moves along the beam: "linear" is an even flow. */
  ease?: "linear" | "easeIn" | "easeOut" | "easeInOut";
  pathOpacity?: number;
  gradientStartColor?: string;
  gradientStopColor?: string;
  delay?: number;
  duration?: number;
  repeat?: number;
  repeatDelay?: number;
  startXOffset?: number;
  startYOffset?: number;
  endXOffset?: number;
  endYOffset?: number;
  /** False: only the path is drawn; the light starts travelling when it turns true. */
  active?: boolean;
}

export const AnimatedBeam: FC<AnimatedBeamProps> = ({
  className,
  containerRef,
  fromRef,
  toRef,
  curvature = 0,
  reverse = false, // Include the reverse prop
  duration = 5,
  delay = 0,
  pathColor = "gray",
  pathWidth = 2,
  lightWidth,
  ease = "easeInOut",
  pathOpacity = 0.2,
  gradientStartColor = "#ffaa40",
  gradientStopColor = "#9c40ff",
  repeat = Infinity,
  repeatDelay = 0,
  startXOffset = 0,
  startYOffset = 0,
  endXOffset = 0,
  endYOffset = 0,
  active = true,
}) => {
  const id = useId();
  const reduced = useReducedMotion();
  // The gradient's animation starts when it mounts, so it mounts only when it may move.
  const moving = active && !reduced;
  const [pathD, setPathD] = useState("");
  const [svgDimensions, setSvgDimensions] = useState({ width: 0, height: 0 });
  const [ends, setEnds] = useState({ startX: 0, startY: 0, endX: 0, endY: 0 });

  // The light's head (x1, y1) runs from one end of the beam past the other; its tail
  // (x2, y2) follows one band behind, so it enters and leaves the beam smoothly.
  const from = reverse ? { x: ends.endX, y: ends.endY } : { x: ends.startX, y: ends.startY };
  const to = reverse ? { x: ends.startX, y: ends.startY } : { x: ends.endX, y: ends.endY };
  const length = Math.hypot(to.x - from.x, to.y - from.y) || 1;
  const band = Math.max(24, length * 0.45);
  const ux = (to.x - from.x) / length;
  const uy = (to.y - from.y) / length;
  const gradientCoordinates = {
    x1: [from.x, to.x + band * ux],
    y1: [from.y, to.y + band * uy],
    x2: [from.x - band * ux, to.x],
    y2: [from.y - band * uy, to.y],
  };

  useEffect(() => {
    const updatePath = () => {
      if (containerRef.current && fromRef.current && toRef.current) {
        const containerRect = containerRef.current.getBoundingClientRect();
        const rectA = fromRef.current.getBoundingClientRect();
        const rectB = toRef.current.getBoundingClientRect();

        const svgWidth = containerRect.width;
        const svgHeight = containerRect.height;
        setSvgDimensions({ width: svgWidth, height: svgHeight });

        const startX = rectA.left - containerRect.left + rectA.width / 2 + startXOffset;
        const startY = rectA.top - containerRect.top + rectA.height / 2 + startYOffset;
        const endX = rectB.left - containerRect.left + rectB.width / 2 + endXOffset;
        const endY = rectB.top - containerRect.top + rectB.height / 2 + endYOffset;

        const controlY = startY - curvature;
        const d = `M ${startX},${startY} Q ${(startX + endX) / 2},${controlY} ${endX},${endY}`;
        setPathD(d);
        setEnds({ startX, startY, endX, endY });
      }
    };

    // Initialize ResizeObserver
    const resizeObserver = new ResizeObserver(() => {
      updatePath();
    });

    // Observe the container element
    if (containerRef.current) {
      resizeObserver.observe(containerRef.current);
    }

    // Call the updatePath initially to set the initial path
    updatePath();

    // Clean up the observer on component unmount
    return () => {
      resizeObserver.disconnect();
    };
  }, [containerRef, fromRef, toRef, curvature, startXOffset, startYOffset, endXOffset, endYOffset]);

  return (
    <svg
      fill="none"
      width={svgDimensions.width}
      height={svgDimensions.height}
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden="true"
      className={cn("pointer-events-none absolute top-0 left-0 transform-gpu stroke-2", className)}
      viewBox={`0 0 ${svgDimensions.width} ${svgDimensions.height}`}
    >
      <path
        d={pathD}
        stroke={pathColor}
        strokeWidth={pathWidth}
        strokeOpacity={pathOpacity}
        strokeLinecap="round"
      />
      {moving && (
        <>
          <path
            d={pathD}
            strokeWidth={lightWidth ?? pathWidth}
            stroke={`url(#${id})`}
            strokeOpacity="1"
            strokeLinecap="round"
          />
          <defs>
            <motion.linearGradient
              className="transform-gpu"
              id={id}
              gradientUnits={"userSpaceOnUse"}
              initial={{
                x1: gradientCoordinates.x1[0],
                x2: gradientCoordinates.x2[0],
                y1: gradientCoordinates.y1[0],
                y2: gradientCoordinates.y2[0],
              }}
              animate={{
                x1: gradientCoordinates.x1,
                x2: gradientCoordinates.x2,
                y1: gradientCoordinates.y1,
                y2: gradientCoordinates.y2,
              }}
              transition={{
                delay,
                duration,
                ease,
                repeat,
                repeatDelay,
              }}
            >
              <stop stopColor={gradientStartColor} stopOpacity="0"></stop>
              <stop stopColor={gradientStartColor}></stop>
              <stop offset="32.5%" stopColor={gradientStopColor}></stop>
              <stop offset="100%" stopColor={gradientStopColor} stopOpacity="0"></stop>
            </motion.linearGradient>
          </defs>
        </>
      )}
    </svg>
  );
};
