/*
 * Magic UI — Animated List (https://magicui.design/docs/components/animated-list).
 * MIT License, see LICENSE.md in this folder.
 *
 * Changed here: `newestFirst={false}` lets a chat read downwards (the original
 * puts each new item on top, like notifications); `loop` starts the list again
 * after a pause; with reduced motion every item is shown at once and nothing
 * moves; "use client" is removed.
 */
import React, {
  useEffect,
  useMemo,
  useState,
  type ComponentPropsWithoutRef,
  type ReactElement,
  type ReactNode,
} from "react";
import { AnimatePresence, motion, type MotionProps } from "motion/react";

import { useReducedMotion } from "@/lib/motion";
import { cn } from "@/lib/utils";

export function AnimatedListItem({ children }: { children: ReactNode }) {
  const animations: MotionProps = {
    initial: { scale: 0, opacity: 0 },
    animate: { scale: 1, opacity: 1, originY: 0 },
    exit: { scale: 0, opacity: 0 },
    transition: { type: "spring", stiffness: 350, damping: 40 },
  };

  return (
    <motion.div {...animations} layout className="mx-auto w-full">
      {children}
    </motion.div>
  );
}

export interface AnimatedListProps extends ComponentPropsWithoutRef<"div"> {
  children: ReactNode;
  delay?: number;
  /** True (Magic UI's default): each new item appears on top. */
  newestFirst?: boolean;
  /** Milliseconds to wait after the last item before starting again; none: no loop. */
  loopAfter?: number;
}

export const AnimatedList = React.memo(
  ({
    children,
    className,
    delay = 1000,
    newestFirst = true,
    loopAfter,
    ...props
  }: AnimatedListProps) => {
    const reduced = useReducedMotion();
    const [index, setIndex] = useState(0);
    const childrenArray = useMemo(() => React.Children.toArray(children), [children]);
    const last = childrenArray.length - 1;

    useEffect(() => {
      if (reduced) return;
      let timeout: ReturnType<typeof setTimeout> | null = null;

      if (index < last) {
        timeout = setTimeout(() => setIndex((prevIndex) => prevIndex + 1), delay);
      } else if (loopAfter !== undefined) {
        timeout = setTimeout(() => setIndex(0), loopAfter);
      }

      return () => {
        if (timeout !== null) {
          clearTimeout(timeout);
        }
      };
    }, [index, delay, last, loopAfter, reduced]);

    const itemsToShow = useMemo(() => {
      const shown = childrenArray.slice(0, (reduced ? last : index) + 1);
      return newestFirst ? shown.reverse() : shown;
    }, [index, childrenArray, newestFirst, reduced, last]);

    if (reduced) {
      return (
        <div className={cn(`flex flex-col items-center gap-4`, className)} {...props}>
          {itemsToShow.map((item) => (
            <div key={(item as ReactElement).key} className="mx-auto w-full">
              {item}
            </div>
          ))}
        </div>
      );
    }

    return (
      <div className={cn(`flex flex-col items-center gap-4`, className)} {...props}>
        <AnimatePresence>
          {itemsToShow.map((item) => (
            <AnimatedListItem key={(item as ReactElement).key}>{item}</AnimatedListItem>
          ))}
        </AnimatePresence>
      </div>
    );
  },
);

AnimatedList.displayName = "AnimatedList";
