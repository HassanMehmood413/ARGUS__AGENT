# Design Document: the landing page

## Overview

One long page that tells one story, in the order a visitor asks the questions
(the "scroll-triggered storytelling" pattern):

| # | Section | Question it answers | Magic UI |
|---|---|---|---|
| 1 | Navigation | Where am I, where can I go? | none |
| 2 | Hero | What is this? (the pitch line, and a cluster Argus keeps serving, in 3D) | AnimatedGridPattern, AnimatedShinyText, ShimmerButton (link); the scene in three.js |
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
without bothering anyone. After a pause to read the endings it plays again by itself,
while it is on the screen (the owner asked for it to keep running rather than for a
replay button). The steps keep their place while hidden, so nothing below them moves.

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

**The hero's 3D story** (the owner's request: "think like Kubernetes and clusters ...
traffic coming, four clusters, one suddenly down, no need to wait for an engineer,
Argus fixing", then a reference picture of clusters around a hub, then "make it a
light panel, think creativity" and "step by step animation text: failure happens,
traffic waiting, Argus fixed"). A light porcelain model in the page's three colours:
four apps of a cluster (checkout, payments, search, cart), each a matte platform of
four white pods, around the ingress, with soft shadows on a dotted floor and a camera
that drifts a few degrees so the depth is felt. Customer traffic, ink dots, streams in
from the left; the ingress spreads it along the lines to the apps. A pod of payments
stops answering: it turns orange with an X, its platform and line turn orange, the
panel warms on that side, and the requests sent to it wait, queued in orange in front
of the platform (a frozen pod makes requests hang: none is lost in the scene). The
alert runs along the line to Argus, an ink owl with orange eyes over the ingress;
Argus flies over, scans the pod and restarts it (a restart is low risk, so it does
not wait for anyone); a new pod rises in an orange ring and the queue drains into it.
A live status card animates its words in at each beat (Magic UI's Text Animate):
"Traffic flowing", "Failure detected", "Traffic waiting", "Argus fixing it", "Fixed",
with one progress dot per beat. The customer traffic card and the app list follow the
same story; the captions under the panel name its four steps. When the alert reaches
Argus, it turns its head towards payments while the requests wait. It loops every
18.5 seconds (`cluster/story.ts` holds the timing all of them share). Every beat of
the card stays up at least 2.5 seconds and every caption at least 3.5, so both can
be read: in the first version "Traffic waiting" was gone after 0.6 seconds.

- The ingress, not Argus, carries the traffic: Argus watches and fixes, so the scene
  does not show it routing anything.
- The glows are soft tints from one small gradient texture, so no post-processing
  library is needed.
- Plain three.js with named imports (`cluster/scene.ts`), no React renderer for it:
  the scene's chunk is loaded only after the first paint and only where it is drawn.
- Steering `design.md`, 3D rules: geometry made in code (about 25k triangles), device
  pixel ratio at most 1.5, no text in the scene (the cards are HTML), no frame drawn
  while it is off-screen.
- On phones, with reduced motion and without WebGL, a still picture stands in
  (`public/hero-cluster.webp`, taken from the scene itself), with the four steps
  written out.

**Argus's messages** keep their look as notification cards (`NoticeCard`), in the
Telegram section. Each card carries the plain label of the state language (steering
`design.md`): Fixed, Needs your approval, Applying fix, Needs a human.

**Motion.** Each section moves at most one or two things, and only to say something:
the cluster's story, the two ways race, the light runs along the beams in the order of
the story, the log types itself, the "Built with" row drifts. Behind the hero, a few
squares of the grid light up softly and fade (the owner asked for it; steering
`design.md` records it as the one looping animation allowed near body text). The owner asked for the
motion to keep going, so the cluster and the race loop while they are on the screen;
the beams tell their story four times; no light runs round a card. With reduced
motion, everything is shown in its final state at once.

**One fix that mattered.** The marquee and the shimmer on the buttons never moved in
the first versions: their animation tokens read variables the component sets on the
element (`--duration`, `--speed`), and as plain `@theme` variables they were resolved
at `:root`, where those do not exist, so the browser dropped the whole animation. They
are `@theme inline` now.

## Architecture

```text
frontend/src/
  App.tsx                      routes: / landing (lazy), /dashboard, /incidents/:id
  pages/LandingPage.tsx        the page: sections in order
  components/landing/          one file per section, and content.ts (all the words)
  components/landing/cluster/  the hero's 3D story: story.ts (timing), scene.ts
                               (three.js), ClusterScene (its canvas, lazy),
                               ClusterHero (still picture, captions, notification)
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
| `terminal.tsx` | all lines at once with reduced motion; grey window dots (three colours) |
| `animated-beam.tsx` | the light runs along the beam itself with an ease-in-out (the original sweeps it across the whole container, so a short beam only flashes); `active` starts it when the page says so; no moving light with reduced motion |
| `marquee.tsx` | the repeated copies are hidden from screen readers |
| `grid-pattern.tsx` | imports the SVG props type (the original uses the React namespace without importing it) |
| `animated-grid-pattern.tsx` | no squares with reduced motion (the grid stays, still) and none while it is off screen; the hero asks for 28 squares on a wide screen, 12 on a narrow one |
| `text-animate.tsx` | still text with reduced motion |
| `animated-shiny-text.tsx`, `magic-card.tsx` | unchanged, except `"use client"` removed (a Next.js marker Vite warns about) |

The first version also used Particles, AuroraText, WordRotate, BorderBeam and Iphone;
the light redesign (P5-L03) removed them, with their files. AnimatedList showed
Argus's messages in the hero until the 3D scene took its place (P5-L04).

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
- the hero's story: four captions and the notification at its end (the app,
  "checkout", stands for any app; what Argus does there is what it does with a pod
  that stops answering: a low-risk restart without asking);
- the parties of the "How it works" diagram, with their pipeline steps;
- the terminal lines: the log of memory-zombie's incident;
- the numbers: about 25 seconds from a fix to verified healthy (measured six times
  in the exit check), 4 actions allowlisted, 2× the most one fix may change a
  limit, 1,700+ tests (1,626 backend and 97 frontend at the end of Phase 4).

## Correctness Properties

### Property 1: Nothing moves with reduced motion

With `prefers-reduced-motion: reduce`, the page renders every number in its final
value, both sides of the race in full and every terminal line, the hero's still
picture with its four steps instead of the 3D scene, and the beams without their
light; the race does not play again; the CSS rule stops every keyframe animation
(shimmer, marquee).

**Validates: Requirements 4.1**

### Property 2: The page says only what is true

Every number on the page is one of the facts in `content.ts`, and every link to the
dashboard goes to `/dashboard`.

**Validates: Requirements 1.3, 3.5**

## Error Handling

The page calls no API: it cannot fail on the network. Its fonts come from Google Fonts
with `display=swap`; without them the system fonts stand in and nothing else changes.
If the 3D scene's chunk cannot be loaded, or the browser refuses a WebGL context, the
hero keeps its still picture: an error boundary and a guard around the renderer catch
both, so the rest of the page never notices.

## Testing Strategy

| Test file | What it covers |
|---|---|
| `src/pages/LandingPage.test.tsx` | the pitch line as the only `h1`, the failures, the cluster's story and its still picture, the problem and no replay button, the diagram's parties and steps, the Telegram section, the links to `/dashboard`, the terminal lines, no em dashes, reduced motion (Property 1), the numbers (Property 2), heading order |
| `src/components/landing/cluster/story.test.ts` | the captions follow the scene's timing, across the loop; every beat and caption stays up long enough to read |
| `src/Root.test.tsx` | `/` is the landing page without a call to the backend, `/dashboard` the dashboard, `/incidents/:id` unchanged |
| `src/App.test.tsx` | the dashboard, now rendered at `/dashboard`, behaves as before |

Tests run in jsdom with stand-ins for the browser APIs it lacks (`matchMedia`,
`IntersectionObserver`, `ResizeObserver`, and a canvas without WebGL, so the hero shows
its still picture there as it would in such a browser). The 3D scene itself is checked
in Chrome: screenshots at each step of its story, and its chunk size in the build.
