# Flinch: what we've built so far

*Status as of November 22, 2026. Private: lives in `prototype/`, which is never published to the website.*

Flinch detects AI agents and bots posing as real people inside games and apps, by how they move and react
rather than what browser or device they use. Tagline: "Humans flinch. Agents don't."

Markets, in order: games first, then learning platforms (Moodle), then smaller banks and credit unions.

---

## 1. At a glance

| Area | What exists | Where |
|---|---|---|
| Public website | Landing page, free agent-audit offer and request form, sample report, dark mode | `main`, repo root, live at www.flinchhq.dev |
| SDK | One drop-in script tag, shadow mode, about 3 KB gzipped | `main`, `prototype/sdk/flinch.js` |
| API and scoring | FastAPI + SQLite, customer keys, retention, a separate scoring process | `main`, `prototype/server/` |
| Detection | Feature extraction, cold-start rules, gradient-boosting model, anomaly score, weak labels | `main`, `prototype/detector/` |
| Honest evaluation | Leave-one-attacker-family-out, bootstrap intervals, first report | `main`, `prototype/detector/evaluate.py`, `prototype/reports/` |
| Audit reports | Plain-English Agent Audit reports, red-team and shadow | `main`, `prototype/audit/` |
| Red-team runner | Attackers run only inside a signed scope, with a kill switch and a tamper-evident log | `main`, `prototype/redteam/` |
| Aim trainer and aimbots | Shooter-style trainer, aim features, four simulated aimbots | branch `games-aim` (pushed) |
| Moodle | Local Moodle 4.5 for demos, `local_flinch` plugin | branch `lms-agents` (pushed) |
| Gift flow | "Gift coins to a friend" in Reflex Arena, task-flow features, attackers | branch `bank-agents` (local only) |

Tests: 171 passing on the latest branch (`bank-agents`), plus lint (ruff) clean.

---

## 2. Repository layout

The repo root is the public website (GitHub Pages). `_config.yml` keeps everything else off the site, including
`prototype/`, `README.md`, `CLAUDE.md` and `.gitignore`. The detector code is never publicly served.

```
flinch/
  index.html, sample-report.html, og.png, brand/, CNAME     public site
  CLAUDE.md                                                  standing rules for coding agents (not published)
  prototype/                                                 the working product (private)
    sdk/  server/  detector/  audit/  redteam/  zoo/
    envs/  dashboard/  loadtest/  examples/  reports/  docs/  tests/
```

Run everything from `prototype/`:

```bash
cd prototype
pytest
ruff check .
uvicorn server.app:create_app --factory --reload --port 8000
```

---

## 3. Public website (`main`)

- **Landing page** (`index.html`): one file, no build step, no tracking scripts, works at 375 px wide and in dark mode.
- **Free agent audit section**: two offers (red-team audit and shadow audit) and a request form with validation,
  an error summary, and a hidden field that traps bots. It opens the visitor's email app; a form service can be
  plugged in later through `data-endpoint`.
- **Sample report** (`sample-report.html`): a real, self-contained red-team audit report from the demo.
- **Security fix (Nov 10):** removed the form's `mailto:` action, which made Chrome mark the page "not fully secure".
  A test now fails if any form targets anything but `https://`.
- **Hosting:** GitHub Pages, DNS on Cloudflare. HTTPS certificate from Let's Encrypt covers both `flinchhq.dev` and
  `www.flinchhq.dev`.

---

## 4. The product (`prototype/`, on `main`)

### 4.1 SDK: `sdk/flinch.js`

```html
<script src="https://cdn.flinchhq.dev/v0/flinch.js" data-key="pk_..." async></script>
```

- **Shadow mode:** observes only. Never blocks, challenges or shows anything to players.
- **Records:** pointer and touch movement and clicks, key timing as a coarse class (letter, digit, space, enter,
  backspace, other: never which key), scroll, focus and visibility, viewport size, and four automation flags.
- **Never records:** typed text, key values, anything from password or card fields, cookies or storage.
- **Respects** Do Not Track and Global Privacy Control (turns off completely). Optional consent mode.
- **Sends** in batches every 2 seconds and when the page is hidden, as plain-text beacons (no CORS preflight).
- **API:** `Flinch.init`, `consent`, `stop`, `track` (app events such as "target appeared"), `flush`, `sid`.
- Never throws into the host page. About 3.3 KB gzipped.

### 4.2 API and storage: `server/`

- **FastAPI + SQLite** (WAL mode, secure delete).
- **Customers and keys:**
  - public keys (`pk_`) can only send data, and only from the customer's allowed origins
  - secret keys (`sk_`) can only read that customer's own sessions; another customer's session is a 404
- **Endpoints:**
  - `POST /v0/ingest`
  - `GET /v0/sessions`, `GET /v0/sessions/{sid}`, `GET /v0/summary`
  - internal admin routes
- **Separate scoring process** (`scorer.py`): sessions are never scored inside a web request.
- **Load test** (200 sessions for 10 minutes): about 100 requests a second, p50 2.5 ms, p99 20 ms, 0 errors.
- **Retention:** raw events deleted after 7 days, keeping only a session summary; summaries deleted after 90 days.
  Sessions in an open audit keep their summary and, if risky, a downsampled pointer path, until the audit closes.
- **Customer tools:** `python -m server.customers` (create, list, rotate keys, set origins), `python -m server.retention`.

### 4.3 Detection: `detector/`

- **Features** (`features.py`): motion, timing, reaction, keyboard, integrity, probes (hidden links, decoys, a live
  challenge) and fingerprint flags. Features that don't apply are left blank (NaN), never 0. Session length and
  raw counts are kept out of training so they can't give the label away.
- **Rules** (`score.py`): one `RULES` table used for cold-start scoring before any model exists.
- **Model** (`train.py`): HistGradientBoosting, with thresholds set at fixed human false-positive rates.
- **Anomaly score** (`anomaly.py`): Isolation Forest trained on human sessions only, used as a feature.
- **Weak labels** (`labeling.py`): the rules as labeling functions, with majority vote and a latent-class model.
  Experimental until checked on real data.
- scikit-learn only, no deep learning, so it runs anywhere.

### 4.4 Honest evaluation: `detector/evaluate.py`

- **Leave one attacker family out:** every number is for an attacker type the model never saw in training.
- **Catch rate at fixed human false-positive rates** (0.1%, 0.5%, 1%), never plain accuracy.
- **Humans grouped by salted IP hash,** so one person is never on both sides of a split.
- **Bootstrap 95% confidence intervals.** A rate below 1/n with n humans is reported as "not measurable".
- **ROC curves** on a log false-positive axis.
- **First report:** `reports/eval-2026-11-04.md`. It had no human sessions yet, so every cell is honestly "not
  measurable". It also showed that some human-type rules fire on bots; that finding stays in the report.
- `make eval-data` then `make eval`.

### 4.5 Agent Audit reports: `audit/`

- Self-contained HTML reports in plain English, shared by red-team and shadow audits.
- **Every flag comes with reasons:** occlusion against typical human values ("Reacted to 14 new targets in under 100 ms").
- **Shadow audit:** `python -m audit.shadow --customer X --from DATE --to DATE` gives the share flagged, top patterns,
  a time-of-day chart in the customer's time zone, and sample sessions.

### 4.6 Red-team runner: `redteam/`

- **Signed scopes only.** A run refuses to start without a validly signed scope file (Ed25519) that's inside its
  time window. There is no flag that skips this.
- **Guard:** every request is routed through the scope check; clicks on forbidden actions are refused.
- **Governor:** one shared rate limit and stop signal. A STOP file or Ctrl+C stops all agents within 5 seconds.
- **Log:** a hash-chained JSON-lines log of every action, with the final hash recorded.
- **Attackers:**
  - naive and humanized scripts
  - simulated computer-use agents (teleporting or smooth pointer)
  - a real LLM agent (Claude, through the Anthropic API or Amazon Bedrock)
- `make demo-redteam` runs everything offline against our own demo game and writes the sample report.
- The demo signing key is committed and may only authorize localhost.

### 4.7 Demo environments: `envs/`

- `game.html`: Reflex Arena (click targets, avoid decoys, a surprise key-press check, a hidden link).
- `quiz.html`: a practice quiz.
- Every session plays the same fixed length, so length can't reveal the label.

---

## 5. Branches in progress

Following the branching rule, work that extends the current product goes straight to `main`, and new directions get
their own branch and merge through a pull request.

### 5.1 `games-aim` (pushed): aim trainer and aimbots, for Riot and Blizzard-style shooters

| Commit | What |
|---|---|
| Phase 1 | `envs/aim.html`: flick, reaction and tracking drills; fixed length; seeded schedule; pointer lock with a cursor fallback; demo-only live score. The SDK records movement deltas under pointer lock |
| Phase 2a | `detector/aim.py`: 23 aim features (reaction, time to target, Fitts's-law fit, overshoot, sub-movements, speed profile, time to fire, shot offset, reaction drill, tracking) with plain-English reasons. Locked and unlocked play give identical features |
| Phase 2b | Four simulated aimbots: `aimbot-snap`, `aimbot-vision`, `aimbot-humanized`, `triggerbot`. They find targets only from canvas pixels, and run only inside a signed scope |

Results so far:
- Snap and vision aimbots are flagged by the cold-start rules.
- The humanized aimbot and the triggerbot are the hard cases, as designed.
- Still to do: tune the humanized and triggerbot tracking, which is too weak.

Next on this branch: a telemetry audit (match-log format, importer, on-prem command-line tool with no network calls),
farming-bot signals for the League and WoW angle, an evaluation with human aim data, and briefs.

### 5.2 `lms-agents` (pushed): Moodle

- **Local Moodle 4.5 LTS** in Docker on `localhost:8080` (`lms/setup.sh`). The scripts never create or store passwords.
- **Seed:** the course *Computer Systems (demo)* with four quizzes and ten test students who have no passwords.
- **`local_flinch` plugin:**
  - adds the SDK to quiz attempt pages only
  - sends quiz events: question type and word count, answer changes, paste size range, navigation, time per page,
    and a salted hash that links pages of one attempt; never question text, answers, names or ids
  - Moodle privacy API provider
- Setup guide: `docs/moodle-local.md`.

Waiting on: the one-time Moodle install by the founder. Then: a red-team adapter for Moodle, education features
(reading time vs question length, answer changes, pastes, navigation), an instructor report, and a log audit.

### 5.3 `bank-agents` (local only): flows that move value

Built as a game feature, not a bank mock-up.

- **Phase 1:** `envs/gift.html`, "Gift coins to a friend" in Reflex Arena: add a friend by gamertag and code, gift
  coins, review, send. Events carry timing only, never what was typed.
- **Phase 2:** `detector/gift.py`, task-flow features: time to send, extra steps, time per field and its spread, paste
  share, time on the review step, corrected mistakes.
- **Phase 3:** attackers on the gift flow (naive, humanized, simulated agents, LLM agents with a key). In a test run
  all 16 finished the task. The naive script and the simulated teleporting agent were flagged; the humanized script
  and the smooth agent need a model trained on human data.

Next: bank-facing outputs (suggested step-up per session, an optional "is this session human?" check) and a
credit-union brief. No sign-in pages and no credential testing are built, by design.

---

## 6. Guardrails built into the code

- **Classify sessions, not people.** No key values, typed text, identity data, or IPs beyond a salted hash.
- **Keep customers apart.** Every read is scoped to the secret key's customer.
- **Flag, never ban.** Every output is a score plus plain-English reasons.
- **Honest metrics only.** Fixed false-positive rates, held-out attacker families, confidence intervals, "not measurable".
- **Scoped red-teaming.** Signed scope required, no bypass, 5-second kill switch, tamper-evident log.
- **Never test against anyone's live game, school or bank** without written permission and a test environment.
- **Copy rules.** Plain English and no em dashes in user-facing text.

---

## 7. What's not done yet (honestly)

- **No real human sessions yet,** so no real catch rates. This is the single most important gap.
- **No customers, pilots or revenue yet.**
- **Not hosted yet:** the API and CDN (`api.flinchhq.dev`, `cdn.flinchhq.dev`) wait on AWS setup and DNS records.
- **Not incorporated yet.**
- **Real LLM agents** have only been tested lightly; most agent data is simulated and labeled that way.

---

## 8. Infrastructure and accounts

| Item | Status |
|---|---|
| GitHub | Private repo `aaf091/flinch`; Pages serves the site |
| Domain | `flinchhq.dev` on Cloudflare DNS, registered Oct 26, 2026 |
| Web filters | Palo Alto lists the site as "Games" and "Newly-Registered-Domain"; a change to Computer-and-Internet-Info was planned. The new-domain label drops around Nov 27 |
| AWS | Activate Founders credits approved; account setup pending |
| Email | aadit@flinchhq.dev |

---

## 9. Next steps (from the current plan)

1. Confirm what's allowed before the OPT EAD start date (NYU OGS), expected in early December.
2. AWS account setup; deploy the API, CDN, backups and volunteer invite links.
3. Collect human sessions from 30 to 50 volunteers; run the first honest evaluation.
4. After the EAD starts: outreach to small browser-game studios, the first free audits, accelerator applications.
5. Target: a delivered audit report and a paid pilot or letter of intent before the YC Spring 2027 deadline
   (expected around Feb 8, 2027).
