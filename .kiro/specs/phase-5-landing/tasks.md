# Implementation Plan: the landing page

## Overview

A task is done only when `make frontend-check` passes (typecheck, tests, build). The
lockfile is written on Linux (`make frontend-lock`) whenever a dependency changes.

## Tasks

- [x] 1. **P5-L01: Foundations** *(owner: implementation)*

  - `motion`, `clsx`, `tailwind-merge`, `lucide-react`; the lockfile written on Linux.
  - `@/` alias; `lib/utils.ts`; theme tokens, keyframes and the reduced-motion rule
    in `index.css`; `dark` on `<html>`; Inter (both replaced in P5-L03).
  - The Magic UI components, adapted as the design says, with their licence.

  *Covers: R4.4, R5*

- [x] 2. **P5-L02: The page** *(owner: implementation)*

  - `content.ts`; the sections; `LandingPage`; routes (`/`, `/dashboard`).
  - Tests: `LandingPage.test.tsx`, `Root.test.tsx` (the routes), `App.test.tsx`.
    Properties 1 and 2.
  - Checked in Chrome at 1440 and 375 px, with and without reduced motion: no
    horizontal scrolling (a light beam on a card that did not clip it had made the
    phone page 49 px too wide), the race starts on a phone too.

  *Covers: R1, R2, R3, R4*

- [x] 3. **P5-L03: Light, three colours** *(owner: implementation)*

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
    from when the diagram is seen, four times. (Later, at the owner's request, a
    light runs along every beam continuously while the diagram is on screen.)
  - Checked in Chrome at 1440, 768 and 375 px, with and without reduced motion; the
    route test no longer races the lazy chunk's first load.

  *Covers: R2.4, R3.1, R3.2, R4.1, R4.6*

- [x] 4. **P5-L04: The hero in 3D, and motion that keeps going** *(owner: implementation)*

  - The owner's review: a 3D hero "like Kubernetes and clusters": traffic coming in,
    one pod suddenly down, no need to wait for an engineer, Argus fixing it; the
    comparison running on by itself instead of "Watch it again"; the "Built with" row
    moving.
  - `cluster/`: the story's timing, the scene in plain three.js (the roadmap's P5-T09
    allows React Three Fiber; it was tried first and dropped: the scene's chunk went
    from 247 KB to 140 KB compressed without it), its lazy canvas, and the hero
    figure with the still picture, the captions and the notification.
  - The still picture is a capture of the scene itself, for phones, reduced motion and
    browsers without WebGL; an error boundary keeps it when the scene cannot load.
  - The race plays again after a pause while on screen; the hero's notification list
    gave way to the scene (`NoticeCard` stays for the Telegram section).
  - The marquee and the buttons' shimmer never moved: their animation tokens are
    `@theme inline` now (see design, "One fix that mattered").
  - New dependency: `three` (and `@types/three`), pre-approved; the lockfile written
    on Linux.
  - Checked in Chrome at 1440, 768 and 375 px, with and without reduced motion,
    through every step of the scene's story.

  *Covers: R2.4, R2.5, R4.1, R4.7, R5.3*

- [x] 5. **P5-L05: The cluster around a hub, on ink** *(owner: implementation)*

  - The owner's reference picture: glowing clusters around a hub, traffic streaming
    in, one failing, recovery, status cards. The owner chose an ink panel in the
    page's three colours over the picture's blue, red and green.
  - Four apps (checkout, payments, search, cart) around the ingress; the ingress, not
    Argus, carries the traffic, and Argus watches from above it, so the scene stays
    true to what Argus does.
  - A pod of payments fails in orange with an X; its requests fall; the alert runs to
    Argus; Argus scans and restarts the pod; the platform glows white again.
  - HTML cards over the scene follow the same timing: customer traffic, failure
    detected, Argus is on it, traffic healthy or recovered, and the app status.
  - Neon look without a post-processing library: additive halos from one small
    gradient texture. A new still picture taken from the scene, without the cards.

  *Covers: R2.5, R4.7*

- [x] 6. **P5-L06: A light model, and the story told step by step** *(owner: implementation)*

  - The owner: "make it a light panel, think creativity" and "step by step animation
    text: failure happens, traffic waiting, Argus fixed"; the customer traffic card
    stays as it was.
  - The scene in light porcelain: matte platforms and pods, soft shadows, a dotted
    floor, ink traffic, orange only for the failure, Argus's eyes and its fix; a slow
    camera drift.
  - Traffic waiting instead of lost: payments' requests queue in front of its platform
    while the pod is frozen, and drain into the new pod when it is checked.
  - One live status card whose words animate in at each beat (Magic UI's Text Animate,
    copied in, still with reduced motion), with a progress dot per beat; the panel
    warms on the failing side while payments is in trouble.

  *Covers: R2.5*

## Exit criteria

1. `/` shows the landing page; `/dashboard` the dashboard; a notification's link opens
   its incident.
2. The page is checked at 375, 768 and 1440 px, with and without reduced motion.
3. `make frontend-check` passes; CI is green.
