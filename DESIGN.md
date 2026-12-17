---
name: Flinch
description: "Humans flinch. Agents don't." A forensic readout, not a security brochure.
colors:
  paper: "#f2f3f1"
  ink: "#0e1116"
  signal: "#2f5bea"
  on-signal: "#ffffff"
  muted: "#4a525c"
  field: "#ffffff"
  error: "#b3261e"
  on-ink: "#e9ecef"
  on-ink-muted: "#9aa3ad"
  signal-on-ink: "#8ea6ff"
  paper-dark: "#0b0d11"
  panel-dark: "#151a21"
typography:
  display:
    fontFamily: "Archivo, Helvetica Neue, Arial, sans-serif"
    fontSize: "clamp(2.5rem, 1.2rem + 4.6vw, 5.25rem)"
    fontWeight: 800
    lineHeight: 0.98
    letterSpacing: "-0.035em"
    fontVariation: "'wdth' 112"
  heading:
    fontFamily: "Archivo, Helvetica Neue, Arial, sans-serif"
    fontSize: "clamp(2.375rem, 1.7rem + 2.9vw, 4.25rem)"
    fontWeight: 700
    lineHeight: 1.02
    letterSpacing: "-0.025em"
    fontVariation: "'wdth' 112"
  body:
    fontFamily: "Atkinson Hyperlegible Next, Atkinson Hyperlegible, system-ui, sans-serif"
    fontSize: "clamp(1.0625rem, 1.02rem + 0.2vw, 1.1875rem)"
    fontWeight: 400
    lineHeight: 1.6
  measure:
    fontFamily: "JetBrains Mono, ui-monospace, Menlo, monospace"
    fontSize: "clamp(0.8125rem, 0.79rem + 0.1vw, 0.875rem)"
    fontWeight: 500
    lineHeight: 1.3
    fontFeature: "'tnum'"
rounded:
  sm: "4px"
  md: "6px"
spacing:
  "1": "4px"
  "2": "8px"
  "3": "12px"
  "4": "16px"
  "5": "24px"
  "6": "32px"
  "7": "48px"
  "8": "64px"
  "9": "96px"
  "10": "128px"
components:
  button-primary:
    backgroundColor: "{colors.signal}"
    textColor: "{colors.on-signal}"
    rounded: "{rounded.md}"
    height: "48px"
    padding: "0 24px"
  button-primary-hover:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.paper}"
  button-secondary:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.paper}"
    rounded: "{rounded.md}"
    height: "48px"
  readout-panel:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.on-ink}"
    rounded: "{rounded.md}"
    padding: "24px"
  field:
    backgroundColor: "{colors.field}"
    textColor: "{colors.ink}"
    rounded: "{rounded.sm}"
    height: "48px"
    padding: "12px"
---

# Flinch design system

## Overview

Flinch reads like an analyst's readout of a real session: a trace, its timing, a score against a stated line, and plain reasons. It is precise, measured and honest. It refuses the category defaults: dark neon dashboards, shield icons, purple gradients and rows of feature cards.

The source of truth is the `:root` block in `index.html`. The prototype dashboard (`prototype/dashboard/index.html`) and the demo game and quiz (`prototype/envs/game.html`, `prototype/envs/quiz.html`) should copy those custom properties by name, with no renaming, when they are restyled.

The physical scene is a studio trust-and-safety lead at a desk in daylight, reading between other dashboards. So the page is light by default, with a dark mode from `prefers-color-scheme`.

## Colors

Restrained strategy: one base, one high-contrast surface and one accent.

- **Paper `#f2f3f1`** is the dominant base: cool and neutral, never cream.
- **Ink `#0e1116`** is the text colour and the one high-contrast surface. As a surface it is used only for the readout panel and the closing band.
- **Signal `#2f5bea`** is the brand wordmark blue. It marks **agents** (traces, "Passed as human" marks, score marks) and the **primary action**, and nothing else. A current step or the current market is shown by ink inversion, not blue.
- **Muted `#4a525c`** is for secondary text (7.5:1 on paper).
- **On the ink surface**, text is `#e9ecef` and secondary text is `#9aa3ad`. The blue is lifted to `#8ea6ff` so it reads at 8:1.
- **Dark mode:** paper becomes `#0b0d11` and the panel becomes `#151a21`, with a hairline border. Signal becomes `#8ea6ff` with dark text on it (`--on-signal`).
- Hairlines are ink at 14% alpha (`--line`), and input borders are ink at 55% (`--line-strong`, 3:1).
- In data, a person is drawn in the text colour and an agent in the accent (`--trace-human`, `--trace-agent`).

`prototype/tests/test_site.py` checks every text pairing against WCAG AA in both schemes.

## Typography

Three faces, one job each:

- **Archivo, expanded to width 112**, for display and headings. Set it heavy and tight, with balanced wrapping, and no larger than 6rem.
- **Atkinson Hyperlegible Next** for all reading text, labels and controls. It was chosen for legibility, and it stays.
- **JetBrains Mono only for measurements and data:** ms values, scores, session IDs, axis labels and status marks. Never use it as a "technical" costume for headings or column headers.

The fluid scale runs from `--step--1` to `--step-5`, sized with `clamp()` between 390 px and 1440 px. Use tabular numerals for figures.

## Layout

- The container is 12 columns, with a 1280 px max width, 24 px column gaps and gutters of `clamp(20px, 4vw, 48px)`.
- Sections are asymmetric: the heading spans columns 1 to 6 and the intro spans 8 to 12, aligned to the baseline.
- Content uses rows and rules (the ledger, the forensic table, timelines), never grids of equal cards.
- Each section is separated by a hairline, with section padding of `clamp(64px, 9vw, 128px)`.
- There is more space above a heading than below it.
- Breakpoints:
  - At 1080 px, columns stack.
  - At 860 px, the timelines and offers reflow.
  - At 560 px, the phone layout applies: the hero facts are hidden, tables become one block per row, and the founder section stacks.
- There is no horizontal scrolling at any width from 375 to 1440. Tests enforce this.

## Elevation & Depth

The page is flat. Only the readout panel lifts, with a soft offset shadow (`0 24px 48px -24px`) in light mode and a hairline border in dark mode. There are no glows, no glass and no halos.

## Shapes

- Radius is 6 px for buttons and panels, and 4 px for fields, chips and marks.
- Lines use one stroke weight throughout: 1.5 px for traces, rules and borders, and 1 px for hairlines.
- Plots and the flinch-test stage share a ten-division measuring grid.
- The FAQ plus/minus and the arrows are drawn in CSS or SVG. Never use glyphs as icons.

## Components

- **Buttons:** 48 px tall.
  - Primary is signal blue. Secondary is an ink fill. Ghost is outlined.
  - Hover inverts ink and paper, and applies only under `(hover: hover)`.
  - Press is `translateY(1px) scale(.98)` over 120 ms.
- **Links:** bold, with an underline that grows from 35% to the full width on hover or focus over 150 ms.
- **Readout:**
  - It shows a session id, a pointer replay plot, timing rows on a stated axis (0 to 3 s), and an idle row on its own track.
  - The score is drawn on a 0 to 1 scale with the 0.50 review line marked, followed by numbered reasons.
  - Hovering, focusing or tapping a reason inverts that reason and dims all evidence except its own.
  - Every figure must come from a real published report.
- **Status marks:** "Caught" is an ink fill. "Passed as human" is a signal outline, because blue means an agent got through.
- **Forms:**
  - Field fill is white, with borders at 55% ink. Focus is a 2 px signal outline.
  - Errors are in `--error`, written as text that names the problem and the fix.
  - Choice chips invert to ink when selected, and radio dots use accent-color ink.

## Motion

- **Easing:** `cubic-bezier(0.16, 1, 0.3, 1)`.
- **Durations:** press 120 ms, UI 150 ms, reveal 380 ms.
- **Properties:** only `transform`, `opacity` and `stroke-dashoffset` animate. A test enforces this.
- **Load sequence**, once:
  1. Header, headline, lede and actions, staggered 70 ms apart.
  2. The readout panel.
  3. The person's path draws on.
  4. The agent's jumps appear, instantly, the way a teleport would.
  5. The timing bars grow.
  6. The score fades in.
- **After load:** sections reveal on scroll by rising 12 px and fading in, through one IntersectionObserver.
- **Safety:** content is visible by default. Hidden starting states exist only under `html.js` and `prefers-reduced-motion: no-preference`. With reduced motion, nothing animates and nothing is hidden.

## Do's and Don'ts

- **Do** show the mechanism with real data, labelled with where it came from.
- **Do** keep honest limits on the page: "Passed as human" rows stay.
- **Do** write in plain English, with no em dashes.
- **Don't** add kickers or eyebrow labels above headings, gradient text, icon tiles or card grids.
- **Don't** claim customers, logos, testimonials, pricing or catch-rate numbers before they are real.
- **Don't** use blue for anything that isn't an agent or the primary action.
- **Don't** load scripts from other hosts. Google Fonts is the only outside host.
