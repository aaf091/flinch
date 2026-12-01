# A guided tour of the Flinch codebase

*Written so you can understand every part of the code before anything new is built. Read it top to bottom with the
code open beside it. About 6,000 lines of product code on `main`, plus tests.*

How to use this guide:
- **Part 1** is the big picture: the life of one session, from a player's mouse to a report.
- **Part 2** is a five-day reading plan, smallest and most central files first.
- **Part 3** maps every guardrail to the exact place in the code that enforces it, and the test that proves it.
- **Part 4** has hands-on exercises. Running and breaking things is the fastest way to learn a codebase.
- **Part 5** covers the three feature branches.

All paths are relative to `prototype/`. Run commands from there, with the virtual environment active
(`source .venv/bin/activate`).

---

## Part 1: The life of one session

Everything in Flinch is about one object: a **session**. It's one page load by one player, recorded as a list of
events. Follow one session through the system:

```
 1. A player's browser
    sdk/flinch.js records events: [t_ms, type, a, b, trusted]
    e.g. [1520.4, "mm", 412, 300, 1]   pointer moved to (412, 300)
         [1840.0, "md", 415, 302, 1]   mouse button down
         [2010.0, "ge", "target_spawn", {...}, 1]   the game reported a target appearing
                │  every 2 s, a text/plain beacon to POST /v0/ingest
                ▼
 2. server/app.py  ingest()
    checks: body size, public key is real, page Origin is allowed for that key,
            rate limit, every event has the right shape (valid_event)
                │
                ▼
 3. server/store.py  Store.ingest()
    creates or extends the session: customer, source (live/lab/redteam), salted IP hash,
    4 automation flags; appends the batch of events. Marks the session "stale" (not yet scored).
                │
                ▼
 4. server/scorer.py  (a separate process)
    loops forever: Store.score_stale() finds sessions changed since their last score
                │
                ▼
 5. detector/features.py  extract(events, fp)
    turns the event list into about 60 numbers: speed, path straightness, reaction time,
    click rhythm, typing timing, probes, automation flags. Missing ones are NaN, never 0.
                │
                ▼
 6. detector/score.py  Scorer.score_features()
    a trained model if data/model.joblib exists, otherwise the cold-start RULES.
    Output: p(human/script/agent), verdict, action tier, reasons.
                │  saved back on the session row (result, scored_at)
                ▼
 7. Reading results
    customers:  GET /v0/sessions, /v0/sessions/{sid}, /v0/summary   (secret key, own sessions only)
    us:         audit/report.py builds a plain-English HTML report from many sessions
                │
                ▼
 8. Retention  (server/retention.py, Store.purge)
    after 7 days raw events are deleted, keeping the summary; summaries go after 90 days.
```

Two other systems feed sessions into the same pipeline:
- **The red-team runner** (`redteam/`) drives attackers against a target and stores each match as a session with
  `source="redteam"`.
- **The demo pages** (`envs/`) with `?label=` produce labeled `lab` sessions used for training and evaluation.

And one system reads the labeled sessions back out:
- **Training and evaluation** (`detector/train.py`, `detector/evaluate.py`) train the model and measure it honestly.

If you keep this one picture in your head, every file below is just one box in it.

---

## Part 2: Five-day reading plan

Each day: read the files in order, then do that day's exercise from Part 4.

### Day 1: What gets recorded (the edges of the system)

| File | Lines | What to look for |
|---|---|---|
| `envs/game.html` | 171 | The demo game. Find `Flinch.track(...)` calls: these are the app events (target appeared, hit, challenge). Note `ROUNDS = 20` is fixed for everyone, and the hidden "honeypot" link |
| `sdk/flinch.js` | 216 | Read the header comment first: it lists exactly what is and isn't recorded. Then `listen()` (the event listeners), `isSecret()` (password fields skipped), `optedOut()` (Do Not Track), `send()` (beacons), and `window.Flinch` (the public API) |
| `envs/quiz.html` | 96 | The second demo. Note `answer_submitted` with a time in ms: it's where "think time" comes from |

**Key idea:** the SDK is deliberately dumb. It records raw timing and positions and never decides anything. All
judgment happens on the server, where attackers can't read or change it.

### Day 2: The server and storage

| File | Lines | What to look for |
|---|---|---|
| `server/config.py` | 61 | `Settings`: every setting, read from environment variables and `.env`. Start here so the rest makes sense |
| `server/app.py` | 244 | `create_app()`. Read `valid_event()` (the event shape check), `ingest()` (every check a batch passes), then the three `/v0/...` read routes and `secret_customer` (how a secret key becomes a customer) |
| `server/store.py` | 452 | The biggest server file. Read the top docstring (the privacy rules), then: `customer_by_key`, `hash_ip`, `new_session`, `ingest`, `session`/`sessions` (always take `customer_id` first), `score_stale`, `purge` |
| `server/scorer.py` | 58 | Why scoring lives in its own process (the docstring explains the load-test finding) |
| `server/customers.py`, `keys.py`, `retention.py` | 173 | Small command-line tools |

**Key idea:** customer separation is enforced in SQL. Every customer-facing read has `WHERE customer_id = ?`, and
there's no default value that could leak another customer's data.

### Day 3: Detection

| File | Lines | What to look for |
|---|---|---|
| `detector/features.py` | 247 | The module docstring lists the feature groups. Read `FEATURES` (the full list), `VOLUME_FEATURES` (never trained on), then `extract()` section by section: motion, timing, reaction, keyboard, integrity, probes |
| `detector/score.py` | 174 | `RULES`: each `Rule` says which class it points to, its weight, a reason, and a test. `heuristic()` adds them up. `Scorer` loads the model bundle and falls back to the rules |
| `detector/anomaly.py` | 73 | Isolation Forest trained on humans only: "how unlike any human is this session?" |
| `detector/train.py` | 297 | Read the docstring (the honest-metrics rules), `training_features()`, `catch_rates()`, `thresholds()`, then `build_bundle()` |
| `detector/labeling.py` | 112 | Optional: rules reused as weak labels. Experimental |

**Key idea:** NaN means "doesn't apply" (no typing in the game, no reaction targets in the quiz). Using 0 instead
would tell the model "zero milliseconds", which is a lie that bots could exploit.

### Day 4: Measuring honestly, and reporting

| File | Lines | What to look for |
|---|---|---|
| `detector/evaluate.py` | 372 | The docstring explains leave-one-family-out. Read `evaluate_family()` (how humans are split by group), `catch_with_ci()` (bootstrap intervals, and where "not measurable" comes from), then `report()` |
| `reports/eval-2026-11-04.md` | | The first real report. Every cell says "not measurable" because there were no humans yet. That's the system being honest, not broken |
| `audit/models.py` | 52 | The `Audit` and `Finding` data shapes |
| `audit/data.py` | 160 | How sessions for one audit are loaded and scored at a chosen false-positive rate (`Calibration`) |
| `audit/reasons.py` | 223 | `TEMPLATES`: two plain-English sentences per feature (high and low). `contributions()`: which features pushed a score up, by swapping each one for the typical human value |
| `audit/findings.py` | 135 | Turns flagged sessions into findings for red-team and shadow audits |
| `audit/report.py` | 482 | The HTML report. Note the `Safe`, `esc` and `el` helpers at the top: everything is escaped by default, so no data can inject HTML into a report |
| `audit/shadow.py`, `manage.py` | 145 | Creating and closing audits |

**Key idea:** a catch rate only means something next to a false-positive rate. "Catches 90% of bots" is meaningless
if it also flags 5% of real players. Every number in this code is "catch rate at X% of humans flagged".

### Day 5: The red-team runner

| File | Lines | What to look for |
|---|---|---|
| `redteam/scope.py` | 252 | The `Scope` model (what a signed permission file contains) and `load_scope()`, the **only** way to get a scope: it checks the Ed25519 signature, the trusted key, the allowed hosts and the time window |
| `redteam/guard.py` | 141 | `Guard.install()` routes every browser request through the scope; `check_click()` refuses forbidden clicks; `Defenses` records what the target's own defenses did |
| `redteam/control.py` | 106 | `Stop` (the shared stop signal, STOP file, Ctrl+C) and `Governor` (one rate limit for all agents, logging every action) |
| `redteam/log.py` | 99 | A hash-chained log: each line includes the hash of the line before, so editing any line breaks the chain |
| `redteam/actor.py` | 139 | Everything an agent can do (`click`, `type`, `press`, `goto`), each going through the Governor and Guard. `CAPTURE_JS` records events in the page the same way the SDK does |
| `redteam/attackers.py` | 115 | `STYLES`: how each attacker moves and how fast it reacts. `LLMDriver`: the real LLM agent loop (screenshot, model, one action) |
| `redteam/tasks.py` | 146 | `DemoAdapter`: what an attacker does on our game and quiz |
| `redteam/run.py` | 291 | Ties it together: `run()` loads the scope, checks the plan, starts browsers, runs agents, records sessions, writes the log |
| `redteam/demo.py`, `demo_server.py` | 106 | `make demo-redteam`: serve our demo pages locally, sign a one-hour localhost scope, run the plan |
| `zoo/` | 370 | The older standalone attacker scripts. `zoo/common.py: check_target()` refuses anything but localhost |

**Key idea:** permission is checked before a browser even opens, and enforced again on every request and click.
There's deliberately no "skip the check" flag anywhere.

---

## Part 3: Where each guardrail lives

| Rule (from `CLAUDE.md`) | Enforced in | Proven by |
|---|---|---|
| No typed text or key values | `sdk/flinch.js`: `keyClass()`, `isSecret()`; `server/app.py`: `valid_event()` only accepts the six key classes | `tests/test_sdk.py`, `tests/test_privacy.py` |
| IPs only as a salted hash | `server/store.py`: `hash_ip()` | `tests/test_privacy.py` |
| Fingerprint reduced to 4 flags | `detector/features.py`: `fingerprint_flags()`; `Store.new_session` | `tests/test_privacy.py` |
| Do Not Track / GPC respected | `sdk/flinch.js`: `optedOut()` | `tests/test_sdk.py` |
| Raw data deleted after 7 days, summaries after 90 | `server/store.py`: `purge()`; `server/retention.py` | `tests/test_retention.py` |
| Customers kept apart | `server/store.py`: `session()`/`sessions()` take `customer_id`; `server/app.py`: `secret_customer` | `tests/test_separation.py`, `tests/test_api.py` |
| Public keys only ingest, only from allowed origins | `server/app.py`: `ingest()` checks `norm_origin(...)` | `tests/test_api.py` |
| Never score inside a request | `server/scorer.py`; read routes only read saved scores | `tests/test_scorer.py`, `tests/test_performance.py` |
| Session length never reaches the model | `detector/train.py`: `TRAIN_EXCLUDE`; fixed rounds in `envs/` | `tests/test_label_leakage.py` |
| Honest metrics | `detector/evaluate.py`, `detector/train.py` | `tests/test_evaluate.py`, `tests/test_metrics.py` |
| Signed scope, no bypass | `redteam/scope.py`: `load_scope()`; `redteam/run.py`: `check_plan()` | `tests/test_redteam_scope.py` |
| Every request and click guarded | `redteam/guard.py` | `tests/test_redteam_guard.py` |
| Stop within 5 seconds | `redteam/control.py` | `tests/test_redteam_control.py` |
| Tamper-evident log | `redteam/log.py` | `tests/test_redteam_log.py` |
| Reports can't be HTML-injected | `audit/report.py`: `Safe`, `esc`, `el` | `tests/test_audit_report.py`, `tests/test_dashboard_xss.py` |
| Detector code never on the public site | `_config.yml` excludes `prototype/` | `tests/test_repo.py`, `tests/test_site.py` |

---

## Part 4: Hands-on exercises

Do these in a scratch branch (`git checkout -b learning`) so nothing you try touches real work. Delete the branch after.

**Day 1: Watch the SDK record.**
1. `uvicorn server.app:create_app --factory --port 8000`
2. Create a lab customer if you don't have one (it prints the keys):
   `python -m server.customers create --id flinch-lab --name "Flinch lab" --origin http://localhost:8000 --lab`
3. Open `http://localhost:8000/envs/game.html?label=human&key=<the lab pk_ key>`, play a round, and open the
   browser's Network tab: watch the `/v0/ingest` requests and read one request body.

**Day 2: Look inside the database.**
1. `sqlite3 data/flinch.db`, then `.tables`, then `SELECT sid, env, label, source, n_events, result FROM sessions ORDER BY created DESC LIMIT 5;`
2. Find your session and check: is there an IP address anywhere? (There shouldn't be, only `ip_hash`.)

**Day 3: Feel the features.**
```bash
python -c "
from tests.helpers import game_events
from detector.features import extract
from detector.score import heuristic
f = extract(game_events(20), {})
print({k: round(v, 3) for k, v in f.items() if v == v})
print(heuristic(f))
"
```
Then change a rule threshold in `detector/score.py` (for example `rt_min < 130` to `< 400`), run
`pytest tests/test_scorer.py -q`, watch what breaks, and read the failing test to see why it exists. Undo the change.

**Day 4: Make a report.**
1. `make demo-redteam` (a few minutes, fully offline).
2. Open `runs/demo/report.html`. For each sentence in a flagged session's reasons, find the template in
   `audit/reasons.py` that produced it.

**Day 5: Test the safety rails.**
1. Edit one character in `runs/demo/scope.yaml` and try to run with it:
   `python -m redteam.run --scope runs/demo/scope.yaml --plan examples/plan.example.yaml`. It should refuse.
2. During `make demo-redteam`, create `runs/demo/<audit-id>/STOP` and watch every agent stop within seconds.
3. Read `runs/demo/<audit-id>/actions.jsonl` and check that each line's `prev` matches the previous line's `hash`.

**Anytime:** `pytest -q` runs everything (about 3 minutes); `pytest tests/test_x.py -q -k name` runs one test.

---

## Part 5: The three feature branches

These add to the same pipeline; nothing about Part 1 changes.

- **`games-aim`:** `envs/aim.html` (aim trainer); the SDK's new `ml` event (mouse movement under pointer lock);
  `detector/aim.py` (23 aim features; `features.normalize()` turns locked movement into positions so locked and
  unlocked play look the same); `redteam/aim.py` (four aimbots that see only screen pixels) and the `flinch-aim`
  adapter. Read in that order. Tests: `tests/test_aim.py`, `tests/test_aim_plan.py`.
- **`lms-agents`:** everything under `lms/`. `setup.sh` and `docker-compose.yml` (local Moodle), `seed/seed.php`
  (demo course), and the `local_flinch` plugin: `classes/hook_callbacks.php` (where the SDK is added to quiz pages)
  and `quiz.js` (the quiz events). Guide: `docs/moodle-local.md`.
- **`bank-agents`:** `envs/gift.html` (gift coins to a friend), `detector/gift.py` (task-flow features), and the
  `send_gift` task in `redteam/tasks.py`. Tests: `tests/test_gift.py`.

To read a branch without switching your working copy: `git diff main..games-aim -- prototype/detector/aim.py`, or
`git checkout games-aim` and come back with `git checkout main`.

---

## Glossary

| Term | Meaning |
|---|---|
| Session | One page load by one player: a list of events plus a score |
| Event | `[t_ms, type, a, b, trusted]`, e.g. a pointer move or an app event (`ge`) |
| Source | `live` (a customer's real players), `lab` (our labeled test pages), `redteam` (our attackers) |
| Family | A kind of attacker (naive, humanized, sim-teleport...). Evaluation holds one family out at a time |
| Shadow mode | Observe only: never block or show anything |
| pk_ / sk_ | Public key (send only) and secret key (read own sessions only) |
| False-positive rate (FPR) | Share of real humans wrongly flagged. Every catch rate is quoted at a fixed FPR |
| Not measurable | With n humans, any rate below 1/n can't be measured, so it isn't reported as a number |
| Scope | A signed permission file listing what a red-team run may touch, and when |
| NaN | "Doesn't apply to this session". Never replaced with 0 |
