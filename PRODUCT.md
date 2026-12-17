# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users
- **Primary:** trust-and-safety and live-ops leads at browser and indie game studios. They are dealing with bots and AI agents that farm currency, boost ranks or fake engagement, and they are deciding whether to request a free agent audit.
- **Secondary:** investors and program reviewers who open the site after an intro or an application. They need to see real proof, honest limits and who is building it.

## Product Purpose
Flinch tells an app when a session is driven by an AI agent or a bot instead of a real person. It reads how a session moves and reacts, and when risk is high it adds a surprise moment that people handle naturally and agents fumble. Success on the site means a studio requests a red-team or shadow audit.

## Positioning
Anti-cheat looks for cheat software on the machine. Web bot tools verify agents that announce themselves. Flinch looks at behavior inside the app (reaction timing, pointer motion, response to a live challenge), so it catches agents driving an untouched browser with a normal mouse and keyboard. Tagline: "Humans flinch. Agents don't."

## Operating Context
- Studios evaluate Flinch through two free audits:
  - a red-team audit: our attacker zoo, run with written permission inside a signed scope
  - a shadow audit: one script tag, scoring real sessions without changing anything for players
- A sample report is published at `/sample-report.html`.

## Capabilities and Constraints
- The public site is GitHub Pages at www.flinchhq.dev. `index.html` is one file with:
  - no build step
  - inline scripts and styles only
  - Google Fonts as the only outside host
  - no tracking or analytics
- `prototype/` and the detector code are never served.
- Markets, in order:
  1. online games (now)
  2. learning platforms such as Moodle (next)
  3. smaller banks and fintech (later)

## Brand Commitments
- The name is Flinch, with the wordmark and icon in `brand/`.
- Copy uses plain English and no em dashes.
- Every output is a score with plain-English reasons: flag, never ban.
- Classify sessions, not people. No typed text, key values or identity data is stored.

## Evidence on Hand
- A working prototype: SDK, scoring API, detector and attacker zoo.
- The rules-only test table on the current page: the naive script and the jumping-pointer agent are caught; the humanized script and the smooth-pointer agent pass as human.
- The sample audit report.
- Sourced market facts:
  - Activision's $8.5B cheat economy estimate
  - the Einstein coursework agent (February 2026)
  - JPMorgan and Schwab blocking outside agents (October 2026)
- The founder bio and photo.
- **Absent, never fabricate:**
  - customers, pilots, logos and testimonials
  - catch-rate numbers from the trained model, which is "not measurable" until real human sessions exist
  - pricing

## Product Principles
1. Honest metrics only. Show limits ("passed as human") next to wins.
2. Flag, never ban. A studio decides what happens to a session.
3. Privacy by construction: sessions, not people.
4. Show the mechanism, so a studio can see why a human and an agent differ.

## Accessibility & Inclusion
WCAG 2.2 AA. Keyboard use is supported throughout, including the flinch test (Space key). All motion respects `prefers-reduced-motion`. Players who use assistive tools must never be punished by the product.
