# Requirements Document

## Introduction

The owner asked for one landing page before any other UI work: "one single landing
page in a very perfect way, very attractive, with a pitch line", built with Magic UI
components. It is the first thing a judge or a visitor sees at the root of the app,
and it leads them to the dashboard.

The page tells the story of Argus as it really works, with what the Phase 4 exit
check showed on the kind cluster: an app breaks, Argus finds the cause, fixes what is
safe by itself, asks in Telegram before anything major, and checks that the fix
worked. Every number and message on the page is true of the code.

The dashboard moves from `/` to `/dashboard`; `/incidents/:id`, which every
notification links to, stays where it is. The haunted graveyard dashboard itself
remains Phase 5's other work.

This spec follows the requirements, design and tasks layout established with Kiro.

## Glossary

- **Landing page**: the page at `/`, outside the dashboard's frame.
- **Pitch line**: the one sentence that says what Argus is for, the page's `h1`.
- **Magic UI**: the component collection at magicui.design (MIT License), whose
  components are copied into the project, not installed as a package.
- **Reduced motion**: the visitor's `prefers-reduced-motion: reduce` setting.

## Requirements

### R1: Where it lives

**User Story:** As a visitor, I want the app's address to open the landing page, so
that I learn what Argus is before I see its dashboard.

#### Acceptance Criteria

1. `/` SHALL show the landing page, without the dashboard's header.
2. The dashboard SHALL be at `/dashboard`; `/incidents/:id` SHALL stay unchanged, so
   every link in a notification keeps working.
3. The page SHALL link to the dashboard from its navigation, its hero and its end.
4. The dashboard's header SHALL link back to the landing page.
5. Connect SHALL be followed by the final call to action directly above the footer, with
   navigation and hero links to `#connect`. The legacy `/connect` route SHALL
   redirect to `/#connect`. Its provider choices, single notification channel,
   private download and manual guide follow the cluster-onboarding spec.

### R2: The pitch

**User Story:** As a judge, I want to understand Argus in one sentence.

#### Acceptance Criteria

1. The hero SHALL carry the pitch line as the page's only `h1`: "Your cluster breaks
   at 3 AM. Argus fixes it, and only wakes you when it matters." (A first draft said
   "fixes it before you wake up"; Argus asks before a major fix, so that was not true.)
   The page's text SHALL use no em dashes, at the owner's request.
2. Under it, one paragraph SHALL say what Argus does: finds the root cause, fixes
   what is safe by itself, asks in Telegram before anything major, checks every fix.
3. The hero SHALL name the failures Argus handles (out of memory, a bad release, a
   crash loop, a hung process).
4. The section right after the hero SHALL make the painful problem plain, in motion
   (the owner's ask: "from the animation the user must understand exactly what
   painful problem Argus solves"): the same incident by hand and with Argus, side by
   side, each with a running clock of the time spent, the hand still typing kubectl
   when Argus is done. 3 AM is the pitch line's example only: the rest of the page
   SHALL hold for any hour (the owner: "anytime it will work, night was only a kind of
   pitch line"). The manual side SHALL say it is a typical incident; the Argus side
   SHALL use durations measured in the exit check. It SHALL play again by itself while
   it is on the screen, with no replay button (the owner's request).
5. The hero SHALL show, in 3D, a cluster serving customer traffic, a pod that stops
   answering, and Argus restarting it before anyone is paged, with captions for each
   step, a status card whose words animate in step by step (failure, traffic waiting,
   Argus fixing, fixed) and the status of the apps (the owner's requests: "traffic
   coming ... one suddenly down, no need to wait for an engineer, Argus fixing", a
   reference picture of clusters around a hub, "a light panel", "step by step
   animation text"). It SHALL use the page's three colours on a light panel, and SHALL
   NOT show Argus carrying the traffic. Where 3D is not drawn, a still picture of the
   same scene SHALL stand in, with the steps written out.

### R3: The story

**User Story:** As a visitor, I want to see how it works and why I can trust it.

#### Acceptance Criteria

1. A "How it works" section SHALL show the pipeline: Detect, Investigate, Approve,
   Fix, Verify, and how Alertmanager, the model, Kubernetes and Telegram connect.
2. Argus's Telegram messages from the exit check SHALL be shown as notification cards,
   not in a drawn phone (the owner's choice): a fix applied by itself, a request with
   Approve and Reject, the result, and an escalation. A Telegram section SHALL explain
   what Argus says, when it asks, how it answers, and what it says when it will not fix
   something.
3. A terminal SHALL show one incident from alert to verified fix, as the log said.
4. A safety section SHALL state the rules that make live fixes safe (four actions
   only, medium and high risk always ask, no restart of a crash loop or of a ready
   pod, bounded fixes, at most once, secrets redacted, dry run by default, least
   privilege).
5. A row of numbers SHALL state only measured or counted facts.
6. The page SHALL name the technology Argus is built on.

### R4: Quality

**User Story:** As any visitor, I want the page to work for me.

#### Acceptance Criteria

1. WITH reduced motion, nothing SHALL move: no 3D scene (its still picture instead),
   no shimmer, no beams, no marquee, no typing, no race; every number and message SHALL
   be shown in its final state.
2. Text SHALL meet a contrast of 4.5:1 against its background; focus SHALL be
   visible; the headings SHALL run from `h1` down without gaps; decorative motion
   SHALL be hidden from screen readers.
3. The page SHALL work from 375 px wide upwards without horizontal scrolling.
4. Icons SHALL be SVG (Lucide), not emoji.
5. The page SHALL ship as its own chunk of JavaScript, so the dashboard does not
   load it.
6. The page SHALL be light and use three colours only: white, near-black ink (with its
   greys for secondary text and lines) and one accent, signal orange. A gradient SHALL
   only be a soft glow of the accent or a fade to white. (The owner's choice after the
   first version, which was dark with several accents: "a proper theme with two to
   three colours, white must be there".)
7. The 3D scene SHALL not slow the page (the owner: "no lag"): it is loaded after the
   first paint, only on wide screens with WebGL, draws nothing while off-screen, keeps
   the device pixel ratio at 1.5 or less, and its chunk stays small (plain three.js,
   no React renderer for it). On phones or when the live renderer is unavailable,
   a prerendered loop SHALL play in view when motion is allowed.

### R5: Magic UI, honestly

**User Story:** As the owner, I want Magic UI components, used correctly.

#### Acceptance Criteria

1. The page SHALL use Magic UI components, copied into
   `frontend/src/components/magicui/`, each changed only where this project needs it
   (reduced motion, accessibility, types), and say so at the top of the file.
2. The MIT License of Magic UI SHALL be kept with the copied components.
3. New npm packages SHALL be only what the components need: `motion`, `clsx`,
   `tailwind-merge`, and `lucide-react` for the icons; for the 3D hero, `three` and its
   types `@types/three` (pre-approved for the 3D landing page in the roadmap).
4. The lockfile SHALL be written on Linux (`make frontend-lock`), as for every
   dependency change.
