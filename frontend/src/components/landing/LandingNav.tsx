import { Link } from "react-router-dom";

import { OwlMark } from "@/components/OwlMark";

const SECTIONS = [
  { href: "#problem", label: "The 3 AM problem" },
  { href: "#how", label: "How it works" },
  { href: "#telegram", label: "Telegram" },
  { href: "#safety", label: "Safety" },
];

/** The landing page's own navigation: sticky, translucent, one primary action. */
export function LandingNav() {
  return (
    <header className="sticky top-0 z-40 border-b border-white/5 bg-background/75 backdrop-blur-md">
      <nav
        aria-label="Main"
        className="mx-auto flex max-w-6xl items-center justify-between gap-4 px-4 py-3 sm:px-6"
      >
        <a href="#top" className="flex min-h-11 items-center gap-2.5 font-semibold tracking-tight whitespace-nowrap">
          <span className="grid size-8 place-items-center rounded-lg bg-spectral-deep/25 ring-1 ring-spectral/40">
            <OwlMark eyes="#fb923c" className="size-5 text-spectral" />
          </span>
          Argus Agent
        </a>
        <ul className="hidden items-center gap-7 text-sm whitespace-nowrap text-muted-foreground lg:flex">
          {SECTIONS.map((section) => (
            <li key={section.href}>
              <a
                href={section.href}
                className="transition-colors duration-200 hover:text-foreground"
              >
                {section.label}
              </a>
            </li>
          ))}
        </ul>
        <Link
          to="/dashboard"
          className="inline-flex min-h-11 items-center rounded-full bg-white/10 px-4 text-sm font-medium whitespace-nowrap transition-colors duration-200 hover:bg-white/15"
        >
          Open the dashboard
        </Link>
      </nav>
    </header>
  );
}
