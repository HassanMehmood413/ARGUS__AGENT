# Implementation Plan: the landing page

## Overview

A task is done only when `make frontend-check` passes (typecheck, tests, build). The
lockfile is written on Linux (`make frontend-lock`) whenever a dependency changes.

## Tasks

- [x] 1. **P5-L01 — Foundations** *(owner: Claude)*

  - `motion`, `clsx`, `tailwind-merge`, `lucide-react`; the lockfile written on Linux.
  - `@/` alias; `lib/utils.ts`; theme tokens, keyframes and the reduced-motion rule
    in `index.css`; `dark` on `<html>`; Inter.
  - The Magic UI components, adapted as the design says, with their licence.

  *Covers: R4.4, R5*

- [x] 2. **P5-L02 — The page** *(owner: Claude)*

  - `content.ts`; the sections; `LandingPage`; routes (`/`, `/dashboard`).
  - Tests: `LandingPage.test.tsx`, `Root.test.tsx` (the routes), `App.test.tsx`.
    Properties 1 and 2.
  - Checked in Chrome at 1440 and 375 px, with and without reduced motion: no
    horizontal scrolling (a light beam on a card that did not clip it had made the
    phone page 49 px too wide), the race starts on a phone too.

  *Covers: R1, R2, R3, R4*

## Exit criteria

1. `/` shows the landing page; `/dashboard` the dashboard; a notification's link opens
   its incident.
2. The page is checked at 375, 768 and 1440 px, with and without reduced motion.
3. `make frontend-check` passes; CI is green.
