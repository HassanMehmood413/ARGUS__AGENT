/*
 * Magic UI — Word Rotate (https://magicui.design/docs/components/word-rotate).
 * MIT License, see LICENSE.md in this folder.
 *
 * Changed here: each word is a span, not an h1 (a page has one h1); screen
 * readers get the whole list once instead of a word that keeps changing; with
 * reduced motion the first word stays; "use client" is removed.
 */
import { useEffect, useState } from "react";
import { AnimatePresence, motion, type MotionProps } from "motion/react";

import { useReducedMotion } from "@/lib/motion";
import { cn } from "@/lib/utils";

interface WordRotateProps {
  words: string[];
  duration?: number;
  motionProps?: MotionProps;
  className?: string;
}

export function WordRotate({
  words,
  duration = 2500,
  motionProps = {
    initial: { opacity: 0, y: -50 },
    animate: { opacity: 1, y: 0 },
    exit: { opacity: 0, y: 50 },
    transition: { duration: 0.25, ease: "easeOut" },
  },
  className,
}: WordRotateProps) {
  const [index, setIndex] = useState(0);
  const reduced = useReducedMotion();

  useEffect(() => {
    if (reduced) return;
    const interval = setInterval(() => {
      setIndex((prevIndex) => (prevIndex + 1) % words.length);
    }, duration);

    // Clean up interval on unmount
    return () => clearInterval(interval);
  }, [words, duration, reduced]);

  const word = words[reduced ? 0 : index] ?? "";

  return (
    <span className="inline-flex overflow-hidden py-2">
      <span className="sr-only">{words.join(", ")}</span>
      <AnimatePresence mode="wait" initial={false}>
        <motion.span
          key={word}
          aria-hidden="true"
          className={cn("inline-block", className)}
          {...(reduced ? {} : motionProps)}
        >
          {word}
        </motion.span>
      </AnimatePresence>
    </span>
  );
}
