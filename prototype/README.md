# Flinch: agent detection prototype

Detects whether a live session is driven by a **human**, a **script**, or an **AI agent**, from behavior inside the app. The same SDK and model work across environments (a game and a quiz here), which is the "general pipeline" claim in small form.

```
envs/ (game, quiz) ──► sdk/flinch.js ──► server/app.py (FastAPI + SQLite)
                                               │
       zoo/ (naive, humanized, LLM agent)      ├─► detector/features.py ─► detector/score.py ─► dashboard/
                                               └─► detector/train.py ─► data/model.joblib
```

## Quick start

Run everything from this `prototype/` folder with Python 3.11.

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python -m playwright install chromium
cp .env.example .env                                   # then fill in FLINCH_IP_SALT
python -m server.customers create --id flinch-lab --name "Flinch lab" --lab \
    --origin http://localhost:8000 --origin http://127.0.0.1:8000   # copy the pk_ into FLINCH_KEY in .env
python -m server.keys create --name me                 # admin key, for the dashboard
uvicorn server.app:create_app --factory --reload --port 8000
```

- Dashboard: http://localhost:8000/dashboard/ (asks for the admin key)
- Game: `http://localhost:8000/envs/game.html?label=human&key=<lab pk_>`
- Quiz: `http://localhost:8000/envs/quiz.html?label=human&key=<lab pk_>`

The game is always 20 rounds and the quiz always 6 questions, for everyone. If groups played different lengths, session length alone would give away the label.

Tests and lint: `pytest` and `ruff check .` (or `make test` and `make lint`).

## Customers and keys

Every session belongs to one customer. `python -m server.customers create` gives each customer two keys, shown once and stored only as hashes:

| Key | Used for |
|---|---|
| `pk_` (public) | In the script tag. Only sends events (`POST /v0/ingest`), and only from the customer's allowed origins: the `Origin` header must match exactly. |
| `sk_` (secret) | `Authorization: Bearer sk_...` on `GET /v0/sessions`, `/v0/sessions/{sid}` and `/v0/summary`. Only ever sees that customer's own sessions; anyone else's session is a 404. |

`rotate` replaces both keys and `origins` changes the allowed origins. Each customer has its own rate limit (default 20,000 requests per minute). Only a `--lab` customer (ours) may label sessions; its sessions are `lab`, customers' are `live`, red-team runs are `redteam`, and shadow audits count only `live`. Internal admin keys (`python -m server.keys`) are for our dev dashboard.

## Running it on a public URL

Set `FLINCH_IP_SALT` first, and add the public origin to the lab customer (`python -m server.customers origins flinch-lab ...`). Anyone with a labeled link can label their own session `human`, so share labeled links only with people you trust and relabel with an admin key if needed. The env pages remove `key` from the address bar after loading so it isn't copied along with the link.

## Collecting data

**Humans.** Send friends the game and quiz links with `label=human` and the lab `pk_` key. To reach people outside your network, expose the server with a tunnel (for example `cloudflared tunnel --url http://localhost:8000`). Tell players what's recorded (see Privacy).

**Bots (label `script`).** The zoo reads `FLINCH_KEY` from `.env`.
```bash
python -m zoo.scripted_bots --tier naive --env game --n 20
python -m zoo.scripted_bots --tier humanized --env game --n 20
python -m zoo.scripted_bots --tier naive --env quiz --n 20
python -m zoo.scripted_bots --tier humanized --env quiz --n 20
```

**LLM agents (label `agent`).** Screenshot, then model, then one action, repeated, with no DOM access.
```bash
python -m zoo.llm_agent --env game --n 5 --pointer teleport   # needs ANTHROPIC_API_KEY, or --provider bedrock
python -m zoo.llm_agent --env game --n 5 --pointer smooth     # evasive agent
python -m zoo.llm_agent --env quiz --n 5
```
Each agent step is one model call with a screenshot, so run a couple of sessions first to see real cost.

Every zoo session records its tier (`naive`, `humanized`, `llm-teleport`, `llm-smooth`). Tiers are the attacker families used in evaluation.

**Scope.** The zoo only runs against this machine's own server (`localhost`, `127.0.0.1`). Other targets will need a signed scope file, and there is no flag to skip that check.

## Training and metrics

```bash
make eval-data                     # labeled attacker sessions from the zoo and simulated agents (~10 minutes)
make eval                          # python -m detector.evaluate: writes reports/eval-<date>.md and ROC SVGs
python -m detector.train --behavior-only   # fit and save the model with its thresholds
```

**The evaluation** (`detector/evaluate.py`) holds out one attacker family at a time. Humans are split into folds grouped by salted IP hash, so one person's sessions are never on both sides. Every method is trained on the other folds plus every family except the held-out one, so each human and the held-out family are scored by a model that never saw them. The threshold for 0.1%, 0.5% and 1% human false-positive rate is picked on those held-out human scores. Catch rates come with bootstrap 95% intervals that resample human sources and attack sessions and re-pick the threshold each time. With n held-out humans a rate below 1/n says "not measurable" (1% needs 100 human sessions, 0.1% needs 1,000).

Methods compared, with and without browser flags (behavior-only is the headline, since stealthy attackers hide the flags):

| Method | What it is |
|---|---|
| rules | the cold-start `RULES` in `detector/score.py` |
| anomaly | Isolation Forest trained on human sessions only (`detector/anomaly.py`) |
| boosting | HistGradientBoosting, the main classifier |
| boosting + anomaly | the anomaly score as an extra feature, cross-fitted so training humans aren't scored by a forest that saw them |
| boosting + weak labels | experimental: also trains on unlabeled lab sessions labeled by the rules (`detector/labeling.py`) |

The report also measures each rule as a labeling function (how often it fires, and how often it's right) and the two label models (majority vote, and a latent-class model fitted by EM). Those accuracies are optimistic, since the rules were written against our own zoo.

**The saved model** includes the anomaly forest (unless `--no-anomaly`), a human baseline for plain-English explanations, and thresholds per false-positive rate from grouped out-of-fold human scores. Audits use exactly those thresholds. Only sessions that reached the end of the game or quiz are used, and session length and counts are never features.

## Latest smoke test (cold-start rules, no model)

Scripted bots only. The LLM-agent tiers need an API key and weren't re-run.

| Attacker | Result | Without the webdriver flag |
|---|---|---|
| Naive script, game | Caught | Still caught: teleport clicks, superhuman reactions, failed live challenge |
| Naive script, quiz | Caught | Still caught: teleport clicks |
| Humanized script, game | Passes as human | Passes |
| Humanized script, quiz | Passes as human | Passes |

Rules catch lazy automation. Evasive bots need the trained model, human data and active challenges. Getting the humanized and smooth-pointer rows right is the work.

## Red-team runs

`python -m redteam.run --scope scope.yaml --plan plan.yaml --report report.html` runs the attacker zoo against a customer's web game, and only inside a signed scope.

- **Scope** (`examples/scope.example.yaml`): customer, exact allowed origins and paths, the test window, max concurrent agents, max actions per minute, test accounts (passwords by environment variable name only), forbidden actions with enforceable `block_paths` and `block_text`, and who authorized it. Sign it with `python -m redteam.scope sign`. The runner refuses to start if the signature is invalid, the window isn't current, or anything is missing.
- **Guard**: every request, navigation, pop-up and WebSocket is checked against the scope; anything outside it is blocked and logged. Clicks on forbidden actions are refused.
- **Control**: one rate limiter for all agents. A `runs/<audit-id>/STOP` file, Ctrl+C or the end of the window stops every agent within 5 seconds.
- **Log**: `runs/<audit-id>/actions.jsonl`, append-only and hash-chained. Check it with `python -m redteam.log verify <path> --expect <final hash from summary.json>`.
- **Plan** (`examples/plan.example.yaml`): attackers (`naive`, `humanized`, `sim-teleport`, `sim-smooth`, `llm-teleport`, `llm-smooth`), how many, and the task. Each run records task success, time taken, what the target's defenses did (CAPTCHA, lockout, rejected requests), screenshots and pointer traces, and every match is scored by the detector.
- Tasks need an adapter per target (`redteam/tasks.py`); only our demo game and quiz have one so far. Simulated agents stand in for LLM agents offline and are labeled as simulated in the report.

`make demo-redteam` does the whole thing offline against our demo game and writes `runs/demo/report.html` (about 3 minutes).

## Agent Audit reports

One report engine serves both audit types: a **red-team audit** (our zoo against a customer's game, with a signed scope) and a **shadow audit** (the customer adds one script tag and we score real sessions for 1 to 2 weeks without blocking anything).

```bash
python -m audit.shadow --customer acme --from 2026-11-10 --to 2026-11-23                  # at the start: opens the audit
python -m audit.shadow --customer acme --from 2026-11-10 --to 2026-11-23 --out report.html  # at the end
python -m audit.manage close shadow-acme-20261110-20261123              # deletes the kept pointer paths
```

Opening the shadow audit at the start matters: an open audit is what keeps replayable paths of risky sessions past the 7-day raw-event retention. Red-team audits are created by `python -m redteam.run` and need a signed scope; the model rejects one without a scope reference. The report is a single HTML file with inline CSS, an embedded font and no external requests, and it prints cleanly to PDF. It has a three-sentence summary, key numbers, findings ranked by severity, sample sessions with a pointer-path replay, method and limits, and next steps. Add analyst findings with `--findings extra.json`, and choose the false-positive rate with `--fpr` (default 0.01).

- **Reasons** are plain English, one template per feature for unusually high and unusually low values (`audit/reasons.py`). With a trained model, the features behind each score are found by occlusion: each one is set to the typical human value, and the change in score is its contribution. Before a model exists, the cold-start rules that fired are used.
- **Thresholds** come from the model file: `detector.train` saves the score threshold for each false-positive rate, set on human sessions the model didn't train on. Without a calibrated model, the report says so instead of claiming a rate.
- **Tests** snapshot the report's structure (`tests/snapshots/`). After a deliberate change, run `UPDATE_SNAPSHOTS=1 pytest tests/test_audit_report.py`.
- The JetBrains Mono font in `audit/assets/` is under the SIL Open Font License (`audit/assets/OFL.txt`).

## Active defenses already in place
- **Live challenge** (game): every session gets one "press K within 3 seconds" prompt before a random round between 5 and 17. It doesn't depend on the live score, so its result is a clean training feature. The humanized bot reads the key from the page and answers it, the way a real DOM-reading attacker would; the naive bot ignores it.
- **Honeypots**: an off-screen "Claim bonus reward" link (game) and a hidden form field (quiz) that only DOM-reading automation touches.
- **Decoys**: red circles mixed in at random; clicking them is logged.

## Shadow mode: the customer's script tag

```html
<script src="https://cdn.flinchhq.dev/v0/flinch.js" data-key="pk_..." async></script>
```

The SDK records pointer, touch and key timing (key class only, nothing from password fields), scroll, focus, visibility and viewport size, and sends batches every 2 seconds and when the page is hidden, with `sendBeacon` and `text/plain` bodies (no CORS preflight). It is about 3 KB gzipped, never throws into the host page, adds nothing visible, uses no cookies or storage, and respects Do Not Track and Global Privacy Control. `data-consent="required"` waits for `Flinch.consent()`. The customer guide is `docs/install.md`.

Shadow reports add the top patterns behind flags and a time-of-day chart. Most customer games won't call `Flinch.track`, so reaction-time signals are usually missing and the report says so.

**Retention job:** `python -m server.retention [--dry-run]` (the server also runs it every 10 minutes).

**Scoring runs in its own process** (`server/scorer.py`, started by the API). Read endpoints return each session's last saved score, or `pending`. The first load test scored inside the API process, and feature extraction starved ingest.

**Load test:** `python -m loadtest.shadow --sessions 200 --minutes 10` starts a local server (one uvicorn worker, SQLite) and reports latency and errors. Results on a MacBook, client and server on the same machine, so read them as the prototype's capacity, not production's:

| Run | Requests | Ingest p50 / p95 / p99 | Errors | `/v0/summary` p50 |
|---|---|---|---|---|
| 200 sessions, 10 min, scoring inside the API | 50,352 | 6 / 2,593 / 4,121 ms | 0.012% | 5,071 ms |
| 200 sessions, 10 min, separate scorer | 59,861 (99/s) | 2.5 / 11 / 20 ms | 0% | 4 ms |
| 200 sessions, 3 min, separate scorer, quiet machine | 17,959 | 2.6 / 13 / 24 ms | 0% | 3 ms |

A 3-minute run started while the test suite was still loading the machine had a p99 of 552 ms, so tail latency is sensitive to CPU contention. Saved scores were caught up with the newest events at the end of each run.

## Privacy
- Flinch classifies **sessions**, not people, and builds no per-person identity template.
- Key **values** and typed text are never recorded, only a coarse key class (letter, digit, space, and so on). The server rejects any key event that carries more. Quiz answers are not sent, only their length and timing.
- IP addresses are stored only as a salted hash (`FLINCH_IP_SALT`).
- The browser environment is reduced to four automation flags. No user agent string, screen size or time zone is sent or stored.
- Raw events are deleted `FLINCH_RETENTION_DAYS` days (default 7) after a session starts, and SQLite overwrites them on disk (`secure_delete`). The session's features and final score are kept, so training and the dashboard still work.
- Sessions in an open audit keep a downsampled pointer path (up to 300 points) if they look risky, plus a 1-in-10 sample of human sessions, so the report can show replays. These are deleted when the audit is closed.
- Still get counsel to review before collecting from the public (GDPR, BIPA).

## Roadmap (not built)
Touch and mobile input, a Unity SDK, OS-level input agents, sequence models on raw trajectories, bot-farm graph analysis, multi-tenant accounts, a review console, task adapters for customer games.
