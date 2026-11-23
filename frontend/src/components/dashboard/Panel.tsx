import { type ReactNode, useId } from "react";

import { cn } from "../../lib/utils";

interface PanelProps {
  title: string;
  /** A decorative icon before the title. */
  icon?: ReactNode;
  className?: string;
  children: ReactNode;
}

/** One part of a page: a card with a heading, named by it for screen readers. */
export function Panel({ title, icon, className, children }: PanelProps) {
  const headingId = useId();
  return (
    <section
      aria-labelledby={headingId}
      className={cn("rounded-2xl border border-border bg-card p-5", className)}
    >
      <h2 id={headingId} className="flex items-center gap-2 text-base font-semibold">
        {icon}
        {title}
      </h2>
      <div className="mt-3">{children}</div>
    </section>
  );
}
