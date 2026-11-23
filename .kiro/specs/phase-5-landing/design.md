# Design Document: the landing page

## Overview

One long page that tells one story, in the order a visitor asks the questions
(the "scroll-triggered storytelling" pattern):

| # | Section | Question it answers | Magic UI |
|---|---|---|---|
| 1 | Navigation | Where am I, where can I go? | — |
| 2 | Hero | What is this? (the pitch line, and the Telegram conversation in a phone) | Particles, AnimatedShinyText, AuroraText, WordRotate, ShimmerButton (link), Iphone, AnimatedList |
| 3 | The 3 AM problem | Which pain does it take away? | BorderBeam, and a race of two timelines (motion) |
| 4 | Numbers | Is it real? | NumberTicker |
| 5 | How it works | How does it work? | AnimatedBeam |
| 6 | In your pocket | What does it feel like? (Telegram) | MagicCard |
| 7 | One incident | What exactly happens? (the log) | Terminal, AnimatedSpan, TypingAnimation |
| 8 | Safety | Why can I let it touch my cluster? | MagicCard, BorderBeam |
| 9 | Built with | What is it made of? | Marquee |
| 10 | Call to action | What now? | ShimmerButton (link), Particles |
| 11 | Footer | Who, licence, source | — |

**The 3 AM problem** (R2.4) is the page's answer to "which pain?". Two cards start
together when they come into view: "Without Argus" walks through six steps at a human
pace (phone, laptop, `kubectl get pods`, `logs`, `describe`, `edit`) while its clock
runs from 03:07 to 03:46; "With Argus" is done at 03:07:34 (the exit check's
durations: the request 5 s after the alert, a 3-second tap, healthy 25 s after the
fix). Then the totals appear, 39 minutes against 34 seconds, and under them what Argus
fixed by itself that night without waking anyone. A button replays the race. The
steps keep their place while hidden, so nothing below them moves.

**Visual system.** Dark only, as the app always was (`color-scheme: dark`): a
near-black night, ghost-white text, Kiroween's spectral purple and pumpkin orange as
accents, and the green of a healthy app for success. Inter for text, the system
monospace for code. SVG icons from Lucide. Argus's mark is an owl, the one awake at 3 AM so
you do not have to be (`OwlMark`, drawn in Lucide's style, as Lucide has no owl; purple with
pumpkin-orange eyes where it stands for the brand; also the favicon and 🦉 in text). Contrast
of every text pair at least 4.5:1.

**Motion.** Each section moves at most one or two things, and only to say something:
particles drift like dust in the dark, the beams carry an alert to Argus and a fix to
the cluster, the conversation arrives message by message. With reduced motion,
everything is shown in its final state at once.

## Architecture

```text
frontend/src/
  App.tsx                      routes: / landing (lazy), /dashboard, /incidents/:id
  pages/LandingPage.tsx        the page: sections in order
  components/landing/          one file per section, and content.ts (all the words)
  components/magicui/          the Magic UI components, copied and adapted
  lib/utils.ts                 cn(): clsx + tailwind-merge, as Magic UI expects
  lib/motion.ts                useReducedMotionSafe(): the one switch for motion
```

- `@/` resolves to `src/` (Vite alias and TypeScript paths), as Magic UI imports it.
- The landing page is a lazy route, so the dashboard's bundle does not grow.
- Its theme tokens (`--color-background`, `--color-border`, accents) live in
  `index.css` next to the graveyard tokens; the keyframes Magic UI needs are added
  there too, with one `prefers-reduced-motion` rule that stops them all.
- Dark styles: `@custom-variant dark` follows the `dark` class on `<html>`, so Magic
  UI's `dark:` styles apply whatever the visitor's system theme is.

## Components and Interfaces

| Magic UI component | Changed here, and why |
|---|---|
| `particles.tsx` | `ReturnType<typeof setTimeout>` instead of a Node type; renders nothing with reduced motion |
| `shimmer-button.tsx` | adds `ShimmerLink` (same look, a real link) for navigation |
| `word-rotate.tsx` | a `span`, not an `h1` per word; the whole list for screen readers |
| `number-ticker.tsx` | shows the final value at once with reduced motion |
| `animated-list.tsx` | option `newestFirst={false}` for a chat that reads downwards; all items at once with reduced motion |
| `terminal.tsx` | all lines at once with reduced motion |
| `aurora-text.tsx` | its keyframes keep the flowing colours but not the rotation and scaling: a long pitch line must not swing |
| `border-beam.tsx`, `animated-beam.tsx` | no moving light with reduced motion |
| `marquee.tsx` | the repeated copies are hidden from screen readers |
| `iphone.tsx` | can show children on its screen; the frame is hidden from screen readers; `className` merged with `cn()` |
| `animated-shiny-text.tsx`, `magic-card.tsx` | unchanged, except `"use client"` removed (a Next.js marker Vite warns about) |

Each file says at the top that it comes from Magic UI and what was changed.
`components/magicui/LICENSE.md` keeps Magic UI's MIT License.

## Data Models

`components/landing/content.ts` holds every word of the page, so it can be checked
against the code in one place:

- the pitch line, the failures (`OOMKilled`, `ImagePullBackOff`, `CrashLoopBackOff`, a
  hung process), the pipeline steps;
- the Telegram conversation: the messages of the exit check, word for word;
- the terminal lines: the log of memory-zombie's incident;
- the numbers: about 25 seconds from a fix to verified healthy (measured six times
  in the exit check), 4 actions allowlisted, 2× the most one fix may change a
  limit, 1,700+ tests (1,626 backend and 97 frontend at the end of Phase 4).

## Correctness Properties

### Property 1: Nothing moves with reduced motion

With `prefers-reduced-motion: reduce`, the page renders no particles canvas, every
number in its final value, every chat message and terminal line, and no element with
a running animation class.

**Validates: Requirements 4.1**

### Property 2: The page says only what is true

Every number on the page is one of the facts in `content.ts`, and every link to the
dashboard goes to `/dashboard`.

**Validates: Requirements 1.3, 3.5**

## Error Handling

The page makes no request: it cannot fail on the network. Without WebGL or canvas
(old browsers, tests), the particles render nothing and the page is unchanged.

## Testing Strategy

| Test file | What it covers |
|---|---|
| `src/pages/LandingPage.test.tsx` | the pitch line as the only `h1`, the sections, the links to `/dashboard`, the Telegram conversation and terminal lines, reduced motion (Property 1), the numbers (Property 2), heading order |
| `src/App.test.tsx` | `/` is the landing page, `/dashboard` the dashboard, `/incidents/:id` unchanged |

Tests run in jsdom with stand-ins for the browser APIs it lacks (`matchMedia`,
`IntersectionObserver`, `ResizeObserver`).
