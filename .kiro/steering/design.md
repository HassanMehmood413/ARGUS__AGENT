---
inclusion: fileMatch
fileMatchPattern: ["frontend/**/*.tsx", "frontend/**/*.ts", "frontend/**/*.css"]
---

# Design system: "Haunted cluster"

Feel: a polished, startup-grade product with a haunted twist. Spooky, never cheesy.
Clarity first: every spooky element must explain system state.

## Colors (CSS variables in frontend/src/index.css)

Use three color families throughout: white, warm ink and signal orange. The landing
and Connect pages are light; `[data-theme="night"]` reverses the dashboard's tokens.

| Token | Light | Night |
| --- | --- | --- |
| --color-background | #FFFFFF | #0C0A09 |
| --color-card | #FFFFFF | #1C1917 |
| --color-paper | #FAFAF9 | #151211 |
| --color-foreground | #0C0A09 | #FAFAF9 |
| --color-muted-foreground | #57534E | #A8A29E |
| --color-faint | #78716C | #8F8984 |
| --color-border | #E7E5E4 | #292524 |
| --color-signal | #EA580C | #FB923C |
| --color-signal-ink | #C2410C | #FDBA74 |

All text must meet WCAG AA contrast on its actual background. Use signal-ink for
small accent text; do not reintroduce a separate color for every status.

## Typography (Google Fonts)
- Headings and body: Geist, with system sans-serif fallback.
- One accent phrase or dashboard title: Instrument Serif italic.
- Code and terminal: Geist Mono, with system monospace fallback.

## State language (dashboard and landing page)
| State | Visual | Plain label |
|---|---|---|
| healthy | calm grave, candle lit | Healthy |
| investigating | Argus's eye open, orange ring | Investigating |
| awaiting approval | glowing orange seal | Needs your approval |
| fixing | turning ritual ring | Applying fix |
| resolved | candle relit, peaceful | Fixed |
| failed / escalated | restless spirit, alert icon | Needs a human |
| crash loop | undead rising | Crash loop |
| out of memory | zombie hand | Out of memory |
| not responding | grave covered in frost, candle flame frozen mid-flicker | Not responding |
Every state always shows its plain label and an icon. Never rely on color alone.
The icon of "not responding" is a snowflake. The state is used when the container is
running but its readiness check fails (frozen-specter).

## Motion
- UI feedback 150-300 ms; storytelling 600-1200 ms; ease-out.
- No endlessly looping animation next to body text. Exceptions, the owner's choice:
  behind the landing hero, squares of the grid keep fading in and out, each at its
  own moment, quickly (1.2 s each way) and faint (at most 18% signal orange); in
  "How it works" a light keeps running along every beam, in its direction, and the
  five steps under the diagram light up one after another; the four Telegram and
  Slack cards take turns wearing the orange border. None of them moves with reduced
  motion or while it is off screen, and each animates only opacity or movement (the
  GPU's work, never a repaint per frame).
- Story text has to be readable: a caption or status line stays up for at least
  2.5 seconds.
- Respect prefers-reduced-motion: replace animation with static states.

## 3D rules
- Low-poly, stylized, isometric; geometry made in code (no downloaded models or
  textures, for license safety and small size); under 50k triangles.
- Cap device pixel ratio at 1.5; lazy-load after first paint; pause when off-screen.
- On the landing page, play a prerendered loop in view on phones and browsers
  without the live renderer. Use the poster with reduced motion or if playback fails.
- Never put text inside the 3D scene. All text is HTML.

## Landing page
The landing page at `/` and Connect at `/connect` use the light theme (spec
`phase-5-landing`, R4.6): white, near-black ink #0C0A09 with its warm greys, and one
accent, signal orange #EA580C (#C2410C for small text). Geist, Geist Mono, and
Instrument Serif italic for one accent phrase. The dashboard uses the night token
values above, with the same typography and three color families.

## Brand
- Argus is the hundred-eyed watcher; the eye is the main motif. Its mark is an owl
  (`OwlMark`, the owner's choice), the one awake at 3 AM.
- The pipeline has one name everywhere (landing page, scroll story, dashboard, README):
  Detect, Investigate, Approve, Fix, Verify. Always these five words, in this order.
- No third-party logos, characters or copyrighted assets anywhere.
- No em dashes in text a person reads (the owner's rule: they read as generated).
  Use a comma, a colon or a full stop instead.
