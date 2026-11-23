# Design Document: the landing page

## Overview

One long page that tells one story, in the order a visitor asks the questions
(the "scroll-triggered storytelling" pattern):

| # | Section | Question it answers | Magic UI |
|---|---|---|---|
| 1 | Navigation | Where am I, where can I go? | none |
| 2 | Hero | What is this? (the pitch line, and Argus's messages) | GridPattern, AnimatedShinyText, ShimmerButton (link), AnimatedList |
| 3 | The problem | Which pain does it take away? | a race of two timelines (motion) |
| 4 | Numbers | Is it real? | NumberTicker |
| 5 | How it works | How does it work? | AnimatedBeam, GridPattern |
| 6 | In your pocket | What does it feel like? (Telegram) | MagicCard |
| 7 | One incident | What exactly happens? (the log) | Terminal, AnimatedSpan, TypingAnimation |
| 8 | Safety | Why can I let it touch my cluster? | none |
| 9 | Built with | What is it made of? | Marquee |
| 10 | Call to action | What now? | ShimmerButton (link), GridPattern |
| 11 | Footer | Who, licence, source | none |

**The problem** (R2.4) is the page's answer to "which pain?". 3 AM is only the pitch
line's example of a bad moment: Argus works at any hour, and the page says so ("at 3
AM or in the middle of a meeting") instead of telling a story of one night. Two cards
start together when they come into view, each with a clock of the time spent since the
alert: "Without Argus" walks through six steps at a human pace (phone, laptop,
`kubectl get pods`, `logs`, `describe`, `edit`) up to 39 min; "With Argus" is done at
34 s (the exit check's durations: the request 5 s after the alert, a 3-second tap,
healthy 25 s after the fix). Then each card says what it cost you, "All 39 minutes"
against "One tap, 3 seconds", and under them what Argus fixed by itself meanwhile
without bothering anyone. A button plays it again. The steps keep their place while
hidden, so nothing below them moves.

**How it works** (R3.1) is one diagram read from left to right: Alertmanager calls
Argus, and Argus talks to the model, to you and to Kubernetes, stacked evenly on the
right. Each party is a tile with its words beside it, facing away from Argus, so no
beam crosses a word, and with the pipeline steps it takes part in (01 Detect, 02
Investigate, 03 Approve, 04 Fix · 05 Verify). Up to a tablet only the titles show,
under the tiles. When the diagram is seen, an orange light runs along each beam in the
order of the story: the alert, the diagnosis, the question to you and your answer, the
fix and its check. It tells the story four times and rests.

**Visual system.** Light, with three colours and no more (R4.6). The first version was
dark with several accents; the owner found it looked generated and asked for "a proper
theme with two to three colours, white must be there", like a startup's site. So:

| Colour | Token | Used for |
|---|---|---|
| White | `background`, `card` (`paper` #fafaf9 for alternate sections) | the page |
| Ink #0c0a09, with its warm greys | `foreground`, `muted-foreground` #57534e, `faint` #78716c, `border` #e7e5e4, `muted` #f5f5f4 | text, lines, buttons; the terminal, the call to action and the footer are ink sections |
| Signal orange #ea580c | `signal`, `signal-ink` #c2410c (small text), `signal-soft` #fff7ed | one accent: what matters, what Argus asks, the beams |

No gradient runs from one hue to another; the only gradients are soft glows of the
orange and fades to white. Geist for text, Geist Mono for code, and Instrument Serif
in italics for one phrase each in the pitch line ("3 AM.") and the call to action
("the first call."). SVG icons from Lucide. Argus's mark is an owl, the one that keeps
watch so you do not have to (`OwlMark`, drawn in Lucide's style, as Lucide has no owl;
ink with orange eyes; also the favicon and 🦉 in text). Contrast on white:
ink 19.8:1, muted 7.6:1, faint 4.8:1, signal-ink 5.2:1; signal orange itself (3.6:1)
only for shapes and large text. The focus ring is signal-ink: 5.2:1 on white, 3.8:1
on ink.

**Argus's messages** are shown as notifications, with Magic UI's Animated List (the
owner chose it over a drawn phone): `NoticeList` in the hero, newest on top, and
`NoticeCard` for one message, which the Telegram section reuses. Each card carries the
plain label of the state language (steering `design.md`): Fixed, Needs your approval,
Applying fix, Needs a human.

**Motion.** Each section moves at most one or two things, and only to say something:
the messages arrive one by one, the two ways race, the light runs along the beams in
the order of the story, the log types itself. Nothing loops endlessly next to text
(steering `design.md`): the list plays once and stays, the beams tell the story four
times, and no light runs round a card. With reduced motion, everything is shown in its
final state at once.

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
- Its theme tokens (`--color-background`, `--color-border`, the signal colours, the
  fonts) live in `index.css` next to the graveyard tokens; the keyframes Magic UI needs
  are added there too, with one `prefers-reduced-motion` rule that stops them all.
- The landing page is light and the dashboard dark. `data-page="landing"` on the
  page's root switches the colour scheme, the body's background and the focus ring
  (`:has()` rules in `index.css`), so the dashboard keeps its own.
- `dark:` styles follow a `dark` class (`@custom-variant dark`), never the system
  theme, so Magic UI's components keep their light styles on a visitor's dark system.
  No element sets the class.

## Components and Interfaces

| Magic UI component | Changed here, and why |
|---|---|
| `shimmer-button.tsx` | adds `ShimmerLink` (same look, a real link) for navigation |
| `number-ticker.tsx` | shows the final value at once with reduced motion |
| `animated-list.tsx` | all items at once with reduced motion |
| `terminal.tsx` | all lines at once with reduced motion; grey window dots (three colours) |
| `animated-beam.tsx` | the light runs along the beam itself with an ease-in-out (the original sweeps it across the whole container, so a short beam only flashes); `active` starts it when the page says so; no moving light with reduced motion |
| `marquee.tsx` | the repeated copies are hidden from screen readers |
| `grid-pattern.tsx` | imports the SVG props type (the original uses the React namespace without importing it) |
| `animated-shiny-text.tsx`, `magic-card.tsx` | unchanged, except `"use client"` removed (a Next.js marker Vite warns about) |

The first version also used Particles, AuroraText, WordRotate, BorderBeam and Iphone;
the light redesign (P5-L03) removed them, with their files.

Each file says at the top that it comes from Magic UI and what was changed.
`components/magicui/LICENSE.md` keeps Magic UI's MIT License.

## Data Models

`components/landing/content.ts` holds every word of the page, so it can be checked
against the code in one place:

- the pitch line, the failures by their Kubernetes names (`OOMKilled`,
  `ImagePullBackOff`, `CrashLoopBackOff`; the hero adds hung processes in words), the
  pipeline steps;
- Argus's messages: the exit check's Telegram messages, shortened (a fix by itself, a
  request, the approval, the result), and its escalation of crash-wraith, each with
  the time since it arrived; the approver's name is a stand-in;
- the parties of the "How it works" diagram, with their pipeline steps;
- the terminal lines: the log of memory-zombie's incident;
- the numbers: about 25 seconds from a fix to verified healthy (measured six times
  in the exit check), 4 actions allowlisted, 2× the most one fix may change a
  limit, 1,700+ tests (1,626 backend and 97 frontend at the end of Phase 4).

## Correctness Properties

### Property 1: Nothing moves with reduced motion

With `prefers-reduced-motion: reduce`, the page renders every number in its final
value, every message, both sides of the race in full and every terminal line, draws
the beams without their light, and offers no replay; the CSS rule stops every keyframe
animation (shimmer, marquee).

**Validates: Requirements 4.1**

### Property 2: The page says only what is true

Every number on the page is one of the facts in `content.ts`, and every link to the
dashboard goes to `/dashboard`.

**Validates: Requirements 1.3, 3.5**

## Error Handling

The page calls no API: it cannot fail on the network. Its fonts come from Google Fonts
with `display=swap`; without them the system fonts stand in and nothing else changes.

## Testing Strategy

| Test file | What it covers |
|---|---|
| `src/pages/LandingPage.test.tsx` | the pitch line as the only `h1`, the failures, the messages arriving one by one, the problem, the diagram's parties and steps, the Telegram section, the links to `/dashboard`, the terminal lines, no em dashes, reduced motion (Property 1), the numbers (Property 2), heading order |
| `src/Root.test.tsx` | `/` is the landing page without a call to the backend, `/dashboard` the dashboard, `/incidents/:id` unchanged |
| `src/App.test.tsx` | the dashboard, now rendered at `/dashboard`, behaves as before |

Tests run in jsdom with stand-ins for the browser APIs it lacks (`matchMedia`,
`IntersectionObserver`, `ResizeObserver`).
