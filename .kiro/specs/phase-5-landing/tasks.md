# Implementation Plan: the landing page

## Overview

A task is done only when `make frontend-check` passes (typecheck, tests, build). The
lockfile is written on Linux (`make frontend-lock`) whenever a dependency changes.

## Tasks

- [x] 1. **P5-L01: Foundations** *(owner: Claude)*

  - `motion`, `clsx`, `tailwind-merge`, `lucide-react`; the lockfile written on Linux.
  - `@/` alias; `lib/utils.ts`; theme tokens, keyframes and the reduced-motion rule
    in `index.css`; `dark` on `<html>`; Inter (both replaced in P5-L03).
  - The Magic UI components, adapted as the design says, with their licence.

  *Covers: R4.4, R5*

- [x] 2. **P5-L02: The page** *(owner: Claude)*

  - `content.ts`; the sections; `LandingPage`; routes (`/`, `/dashboard`).
  - Tests: `LandingPage.test.tsx`, `Root.test.tsx` (the routes), `App.test.tsx`.
    Properties 1 and 2.
  - Checked in Chrome at 1440 and 375 px, with and without reduced motion: no
    horizontal scrolling (a light beam on a card that did not clip it had made the
    phone page 49 px too wide), the race starts on a phone too.

  *Covers: R1, R2, R3, R4*

- [x] 3. **P5-L03: Light, three colours** *(owner: Claude)*

  - The owner's review of the first version: too many colours, it looked generated;
    "a proper theme with two to three colours, white must be there"; a library
    component instead of the drawn phone. The owner chose a light base, signal orange
    and Magic UI's notification list.
  - Light tokens (white, ink, signal orange); Geist, Geist Mono, Instrument Serif;
    every section restyled; ink sections for the terminal, the call to action and the
    footer; the light page switches its own colour scheme and focus ring.
  - `NoticeList` and `NoticeCard` (Animated List) instead of the phone; `GridPattern`
    added; Particles, AuroraText, WordRotate, BorderBeam and Iphone removed. The list
    plays once; nothing loops next to text (steering `design.md`).
  - The Telegram section gains a fourth point: what Argus says when it will not fix
    something (the exit check's escalation).
  - No em dashes in the page's text, at the owner's request; the pitch line reads
    "Argus fixes it, and only wakes you when it matters." A test keeps them out.
  - Any hour, not one night (the owner: the night is only the pitch line): the race's
    clocks show the time spent (39 min against 34 s) and end with "Your part"; the
    messages show the time since they arrived; the call to action reads "Let Argus
    take the first call."
  - "How it works" redrawn at the owner's request: one left-to-right diagram, the
    parties stacked evenly, words beside the tiles and never under a beam, each with
    its pipeline steps; the light runs along each beam in the order of the story,
    from when the diagram is seen, four times.
  - Checked in Chrome at 1440, 768 and 375 px, with and without reduced motion; the
    route test no longer races the lazy chunk's first load.

  *Covers: R2.4, R3.1, R3.2, R4.1, R4.6*

## Exit criteria

1. `/` shows the landing page; `/dashboard` the dashboard; a notification's link opens
   its incident.
2. The page is checked at 375, 768 and 1440 px, with and without reduced motion.
3. `make frontend-check` passes; CI is green.
