# Netvrio design direction

Design Read: **a real-time operations console for payment-risk analysts, in a calm instrument-panel style (graphite, warm ink, one violet accent), dials ENERGY 1 / RHYTHM 2 / MOTION 2.**

This file is the direction anti-slop (R-37) asks for, plus the one-line reason for every major choice (R-31).
Rules referenced: [miqdadbadjuber/anti-slop](https://github.com/miqdadbadjuber/anti-slop) R-01 to R-40.

## Dials

| Dial | Value | Reason |
|---|---|---|
| ENERGY | 1 (calm) | Analysts watch this for hours; the data should be the loudest thing on screen. |
| RHYTHM | 2 | Queue and stream sit side by side; charts below vary in size by importance, not a uniform card grid. |
| MOTION | 2 | Only state transitions: new-row highlight (arrival is information), button press depth. No loops, pulses or floating effects. `prefers-reduced-motion` turns all of it off. |

## Hierarchy (C-3, R-20)

The screen is built around the operator's one decision: **which payments need a human now?**

1. Review queue ("Needs a decision") is the focal point, with working Approve and Decline actions.
2. Event stream next to it, for investigation (click or Enter opens the pipeline trace).
3. A single status strip instead of a wall of stat cards. Every figure is computed from real events.
4. Charts last, each titled with the question it answers.

The default "sidebar + four stat cards + chart + table" shell was rejected for this reason.

## Tokens

| Token | Value | Reason |
|---|---|---|
| canvas / surface / raised | `#0a0c11` / `#10131a` / `#171b24` | Midnight graphite (P2 redesign): a cooler, deeper base so the violet accent and status colours carry the hierarchy in a dense command-centre layout. |
| ink / muted / subtle | `#e9ebf1` / `#afb5c3` / `#8a92a5` | Cool off-white text to match the base. Subtle stays ≥ 5:1 on surface (R-25). |
| allow / review / block | `#6cc58f` / `#e2a945` / `#f0705f` | Functional status colours only; never decoration. |
| zombie / accent | `#a996ff` (soft fill `rgba(169,150,255,.12)`) | The single deliberate accent: active navigation, selected cases and agent nodes, focus rings, and Zombie Card Saver findings. Zombie Card Saver and card exposure are the product's signature finding, so this is the one colour that pulls the eye. |
| Radii | 3 / 5 / 6 px | Small and consistent (R-11); nothing is pill-shaped. |
| Shadows | Overlays only (drawer, palette) | Elevation marker, not decoration (R-12). Panels are flat with a 1px line. |

Palette = graphite + ink (2 core) + violet (1 accent). Status colours are semantic, not brand (R-29).
Theme: **dark only**. Reason: operations rooms run dim and screens stay on all shift; a light mode would be untested, so no toggle ships (R-21, R-34).

## Type

- **IBM Plex Sans** for the interface: engineered for technical UIs, distinct letterforms at small sizes.
- **IBM Plex Mono** only for data: amounts, IDs, hashes, timestamps, so columns align (R-06: mono is for data, not style).
- Self-hosted via `@fontsource` so the strict `Content-Security-Policy` (no third-party origins) stays intact.
- Sentence case labels. No wide-tracked uppercase eyebrows.

## Components

| Component | Choice | Reason |
|---|---|---|
| PlateButton | Pushable button: chamfered face over a darker edge that drops on press (pattern after Josh Comeau's 3D button write-up). | Used only for actions that change state (approve, decline, start traffic, verify), so they feel physically different from navigation. |
| Tags | Small square-cornered tags | Only for real state: decision, risk level, source health (R-09). |
| Left stripe | 2px violet or red rule | Marks a real state only: zombie item, the stage that stopped a request (R-01/R-31). |
| Command palette | Ctrl/⌘K | Every command performs a real action and reports its result (R-26). |
| Shell | Collapsible sidebar, sticky top bar with breadcrumb and command button | Layout pattern from navbar.gallery sidebar/search examples; no branding taken. |
| Mark | Flat monoline shield | No gradient, glow or sparkle (R-01, R-04). |

## Copy

No em dashes, no buzzwords, no invented numbers (R-02, R-16, R-17). Empty, loading and error states name the cause and the next step (R-27).
Status claims are measured in the browser (API responding, stream connected) or labelled honestly ("NOT CONNECTED", "NOT VERIFIED / CONTRACT TESTED").

## References used

- anti-slop rule set (R-01 to R-40) for the audit and this gate.
- navbar.gallery (sidebar + search patterns), cta.gallery (two-action pattern used for Approve / Decline) via the vishnuai.in resource list. Layout only, no branding.
- Josh Comeau, "Building a Magical 3D Button" for the PlateButton mechanics.
- Libraries: Recharts 3 (MIT), lucide-react (ISC), @fontsource IBM Plex (OFL).

## Delivery gate (self-audit, 2026-11-09)

| Block | Result | Evidence |
|---|---|---|
| Hard gate | PASS | No em dashes in UI copy (grep). No horizontal overflow at 375px (`scrollWidth == innerWidth`). No fabricated data: every number derives from live events or API responses. All controls do real work (tests cover approve/decline, palette commands). Keyboard: rows, drawer (Esc), palette (arrows, Enter, Esc). |
| Purpose gate | PASS | Accent, stripes, shadows, mono, motion each have a reason above. |
| Liveliness | PASS | Dials declared; focal point is the review queue; one accent; identity motif = plate buttons + shield mark. |
| Quality locks | PASS with one note | Tap targets ≥ 36px on desktop controls, 44px for mobile navigation. Filter tabs are 36px, below the 44px mobile ideal; acceptable for a desktop-first console, listed here rather than hidden. |

## P2 additions

- **Grouped navigation** (Monitor / Investigate / Intelligence & trust) so the agentic workflow has its own place instead of hiding in an event drawer.
- **Agent execution graph**: left-to-right by dependency depth. Node colour is the recorded trace status; nothing animates as "working" unless a trace entry says running.
- **Investigation workspace**: split pane (queue / case). Findings carry a strength dot (red strong, amber moderate, grey weak, violet context) and evidence-id chips; the verifier result sits next to the disposition.
- **Relationship graph**: entities on an inner ring, cases on an outer ring, colour by entity type, with a table view of every edge for accessibility.
- **Motion**: one 220 ms fade-up when a case opens; still off under `prefers-reduced-motion`.

## 3D and motion (Dec 2026)

No animation or 3D library: CSS 3D transforms, SVG and `requestAnimationFrame` only (decision of Dec 9). Code lives in `frontend/src/motion.css` and `frontend/src/components/motion.tsx`.

- **Depth:** every `Panel` carries a lit top edge and a soft shadow (`.depth`). Key figures sit on `Tilt` cards that lean toward the pointer, with a violet sheen.
- **Entrance:** each page's blocks rise in sequence (`.page-enter`), list rows stagger (`.stagger`), and numbers ease to new values (`CountUp`). Count-up animates a real value. It never shows a number that was not recorded.
- **Overview:** isometric 3D columns for allowed, review, blocked and rejected counts in the live buffer.
- **Agent pipeline:** agents are slabs on a tilted stage that flattens on hover for reading. Nodes appear in recorded trace order, and **Replay** re-plays that order without re-running anything. Light flows along an edge only when both agents completed, and the halo pulses only on a recorded `running` status.
- **Relationship graph:** each entity type has its own depth layer. The graph sways slowly, pauses on hover, and turns by dragging. The table beside it stays the accessible view.
- **Reduced motion:** with `prefers-reduced-motion`, every animation, tilt and sway is off and the views are static.
