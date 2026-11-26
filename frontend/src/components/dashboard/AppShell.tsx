import { Lock, LockOpen } from "lucide-react";
import { OrganizationSwitcher, SignOutButton } from "@clerk/react";
import { type ReactNode, useEffect, useId, useRef, useState } from "react";
import { Link, NavLink } from "react-router-dom";

import { getAccessCode } from "../../api/client";
import { cn } from "../../lib/utils";
import { useIncidents } from "../../state/IncidentsProvider";
import type { Health } from "../../types/incident";
import { AccessCodeField } from "../AccessCodeField";
import { OwlMark } from "../OwlMark";
import { useDashboardAccount } from "./DashboardAuth";

const PAGES = [
  { to: "/dashboard", label: "Applications" },
  { to: "/incidents", label: "Issues and fixes" },
  { to: "/setup", label: "Setup" },
  { to: "/#connect", label: "Connect a cluster" },
];

function Navigation({ className }: { className?: string }) {
  return (
    <nav aria-label="Dashboard" className={className}>
      <ul className="grid grid-cols-2 gap-1 sm:flex sm:flex-wrap">
        {PAGES.map((page) => (
          <li key={page.to} className="min-w-0">
            <NavLink
              to={page.to}
              className={({ isActive }) =>
                cn(
                  "flex h-full min-h-11 items-center justify-center rounded-full px-2 text-center text-sm font-medium transition-colors duration-150 sm:px-3.5",
                  isActive
                    ? "bg-foreground/10 text-foreground"
                    : "text-muted-foreground hover:text-foreground",
                )
              }
            >
              {page.label}
            </NavLink>
          </li>
        ))}
      </ul>
    </nav>
  );
}

/**
 * The run mode in words: whether a fix changes the cluster, and the demo. On a
 * phone the first words only; the rest from 640 px.
 */
function Mode({ health }: { health: Health }) {
  const [words, rest] = health.dryRun
    ? ["Dry run", ": nothing is changed"]
    : ["Live", ": fixes are applied"];
  return (
    <span className="flex items-center gap-1.5">
      <span className="rounded-full border border-border px-2.5 py-1 text-xs font-medium whitespace-nowrap text-muted-foreground">
        {words}
        <span className="hidden sm:inline">{rest}</span>
      </span>
      {health.demoMode && (
        <span className="hidden rounded-full border border-border px-2.5 py-1 text-xs font-medium text-muted-foreground sm:inline">
          Demo
        </span>
      )}
    </span>
  );
}

function LiveDot({ connected }: { connected: boolean }) {
  // "Connecting" the first time, "Reconnecting" after the stream dropped.
  const [wasConnected, setWasConnected] = useState(connected);
  useEffect(() => {
    if (connected) {
      setWasConnected(true);
    }
  }, [connected]);
  const label = connected
    ? "Connected"
    : wasConnected
      ? "Reconnecting…"
      : "Connecting…";
  return (
    <p
      role="status"
      className="flex items-center gap-2 text-sm text-muted-foreground"
    >
      <span
        aria-hidden="true"
        className={cn(
          "size-2 rounded-full",
          connected ? "bg-foreground" : "border border-faint bg-transparent",
        )}
      />
      {label}
    </p>
  );
}

/** The access code behind a button, for a dashboard that needs one. */
function Unlock() {
  const panelId = useId();
  const [open, setOpen] = useState(false);
  const [saved, setSaved] = useState(() => getAccessCode() !== null);
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) {
      return;
    }
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
      }
    };
    const onPointer = (event: PointerEvent) => {
      if (root.current && !root.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onPointer);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("pointerdown", onPointer);
    };
  }, [open]);

  const Icon = saved ? LockOpen : Lock;
  const label = saved ? "Unlocked" : "Unlock";

  return (
    <div ref={root} className="relative">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((value) => !value)}
        className="inline-flex min-h-11 min-w-11 cursor-pointer items-center justify-center gap-2 rounded-full border border-border px-3 text-sm font-medium transition-colors duration-150 hover:bg-foreground/5"
      >
        <Icon
          aria-hidden="true"
          className={cn("size-4", !saved && "text-signal")}
        />
        <span className="sr-only sm:not-sr-only">{label}</span>
      </button>
      {open && (
        <div
          id={panelId}
          className="absolute top-full right-0 z-40 mt-2 w-[min(22rem,calc(100vw-2rem))] rounded-2xl border border-border bg-card p-4 shadow-2xl shadow-black/50"
        >
          <AccessCodeField
            onChange={(value) => {
              setSaved(value);
              if (value) {
                setOpen(false);
              }
            }}
          />
        </div>
      )}
    </div>
  );
}

/**
 * The dashboard's frame (spec phase-5-haunted-ui): the owl, the pages, whether
 * the live stream is up, the run mode in words, and "Unlock" when decisions
 * need the access code. Everything inside is drawn at night.
 */
export function AppShell({ children }: { children: ReactNode }) {
  const { connected, health } = useIncidents();
  const account = useDashboardAccount();

  return (
    <div data-theme="night" className="flex min-h-dvh flex-col">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-50 focus:rounded-full focus:bg-signal focus:px-4 focus:py-2 focus:text-background"
      >
        Skip to content
      </a>
      <header className="relative z-30 border-b border-border bg-background/85 backdrop-blur-md sm:sticky sm:top-0">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-4 gap-y-1 px-4 py-2">
          <Link
            to="/"
            className="flex min-h-11 items-center gap-2 text-base font-semibold"
            title="About Argus Agent"
          >
            <OwlMark className="size-7" eyes="var(--color-signal)" />
            Argus <span className="sr-only">Agent</span>
          </Link>
          <Navigation className="order-last w-full lg:order-none lg:w-auto" />
          <div className="ml-auto flex items-center gap-2 sm:gap-3">
            {health && <Mode health={health} />}
            <LiveDot connected={connected} />
            {account ? (
              <SignOutButton>
                <button type="button" className="min-h-11 rounded-full border border-border px-3 text-sm font-medium whitespace-nowrap hover:bg-foreground/5">
                  Sign out
                </button>
              </SignOutButton>
            ) : health?.accessCodeRequired && <Unlock />}
          </div>
        </div>
        {account && (
          <div className="mx-auto flex max-w-6xl items-center gap-2 px-4 pb-2">
            <OrganizationSwitcher hidePersonal />
            <span className="text-xs text-muted-foreground">{account.canApprove ? "Administrator" : "Read only"}</span>
          </div>
        )}
        {health?.llmBudgetReached && (
          <p
            role="status"
            className="border-t border-border bg-signal-soft px-4 py-2 text-center text-sm text-signal-ink"
          >
            Today's model budget is used up: until midnight UTC the built-in
            rules diagnose, and every fix waits for a person.
          </p>
        )}
      </header>
      <main
        id="main"
        className="mx-auto w-full min-w-0 max-w-6xl flex-1 px-4 py-8 wrap-anywhere sm:py-10"
      >
        {children}
      </main>
    </div>
  );
}
