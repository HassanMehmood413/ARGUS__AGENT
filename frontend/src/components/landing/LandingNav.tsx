import { Link } from "react-router-dom";

import { OwlMark } from "@/components/OwlMark";

const SECTIONS = [
  { href: "#problem", label: "The problem" },
  { href: "#how", label: "How it works" },
  { href: "#telegram", label: "Telegram & Slack" },
  { href: "#safety", label: "Safety" },
];

/** The landing page's own navigation: sticky, translucent, one primary action. */
export function LandingNav() {
  return (
    <header className="sticky top-0 z-40 border-b border-border/80 bg-white/80 backdrop-blur-md">
      <nav
        aria-label="Main"
        className="mx-auto flex max-w-6xl items-center justify-between gap-4 px-4 py-3 sm:px-6"
      >
        <a
          href="#top"
          className="flex min-h-11 items-center gap-2 font-semibold tracking-tight whitespace-nowrap text-foreground"
        >
          <OwlMark eyes="#ea580c" className="size-6 text-foreground" />
          Argus Agent
        </a>
        <ul className="hidden items-center gap-7 text-sm whitespace-nowrap text-muted-foreground lg:flex">
          {SECTIONS.map((section) => (
            <li key={section.href}>
              <a
                href={section.href}
                className="transition-colors duration-200 hover:text-signal-ink"
              >
                {section.label}
              </a>
            </li>
          ))}
          <li>
            <Link
              to="/connect"
              className="transition-colors duration-200 hover:text-signal-ink"
            >
              Connect your cluster
            </Link>
          </li>
        </ul>
        <Link
          to="/dashboard"
          className="inline-flex min-h-11 items-center rounded-xl bg-foreground px-4 text-sm font-medium whitespace-nowrap text-white transition-colors duration-200 hover:bg-stone-800"
        >
          Open the dashboard
        </Link>
      </nav>
    </header>
  );
}
