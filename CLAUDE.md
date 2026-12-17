# Flinch

Flinch is a pre-seed startup that detects AI agents posing as real people inside apps. Games come first, then learning platforms (Moodle), then smaller banks. Tagline: "Humans flinch. Agents don't."

## Repo layout

The repo root is the public website, served by GitHub Pages at https://www.flinchhq.dev (`index.html`, `sample-report.html`, `og.png`, `brand/`, `CNAME`, and `robots.txt`, `sitemap.xml`, `llms.txt` for search and AI crawlers). `_config.yml` keeps everything else off the site, including `prototype/` and this file. Keep it that way: the detector code must never be publicly served. The site's design system (tokens, type, motion rules) is in `DESIGN.md`, and product truth for design work is in `PRODUCT.md`; both are private working files, as is `.impeccable/`. Reuse the `:root` tokens in `index.html` when restyling the prototype UIs.

The working prototype lives in `prototype/`. Run all commands from there.

- `sdk/flinch.js`: the drop-in shadow-mode SDK (`<script src=".../v0/flinch.js" data-key="pk_..." async>`). Records pointer, touch and key timing (key class only, nothing from password fields), never key values or typed text; no cookies or storage; respects Do Not Track and Global Privacy Control; never throws into the host page
- `docs/install.md`: the customer install guide (private until the CDN and API domains are live)
- `loadtest/`: `python -m loadtest.shadow --sessions 200 --minutes 10`
- `envs/game.html`, `envs/quiz.html`: demo environments
- `server/`: FastAPI + SQLite API (`app.py`), a separate scoring process (`scorer.py`: never score customer sessions inside a request), storage and retention (`store.py`, `retention.py`), customers and their pk_/sk_ keys (`customers.py`), internal admin keys (`keys.py`), settings (`config.py`)
- `detector/`: `features.py`, `score.py` (the `RULES` table and scoring), `train.py` (HistGradientBoosting + anomaly feature, saves thresholds), `anomaly.py` (Isolation Forest on humans), `labeling.py` (rules as labeling functions, majority vote and a latent-class label model), `evaluate.py` (leave-one-family-out harness)
- `reports/`: `eval-<date>.md` evaluation reports and their ROC SVGs (`make eval`), committed so results have a history. Bad numbers stay in.
- `zoo/`: attacker zoo with naive and humanized Playwright scripts, plus an LLM computer-use agent with a teleport or smooth pointer
- `dashboard/index.html`: dev dashboard
- `redteam/`: runs the zoo against a customer's web game inside a signed scope (`scope.py`, `guard.py`, `control.py`, `log.py`, `run.py`); `make demo-redteam` runs it offline against our demo game
- `audit/`: the Flinch Agent Audit report engine, shared by red-team and shadow audits (`models.py`, `reasons.py`, `findings.py`, `report.py`, `manage.py`); `python -m audit.shadow --customer X --from DATE --to DATE` builds a shadow audit
- `tests/`: pytest suite

```bash
cd prototype
pytest
ruff check .
uvicorn server.app:create_app --factory --reload --port 8000
```

## Standing rules

- **Classify sessions, not people.** Never store key values, typed text, IPs beyond a salted hash, or identity data. Delete raw events after scoring, after a configurable retention window (`FLINCH_RETENTION_DAYS`, default 7 days), keeping only the session summary; delete summaries after `FLINCH_SUMMARY_RETENTION_DAYS` (default 90). The one exception: sessions in an open audit keep their summary and, if they look risky, a downsampled pointer path (at most 300 points of x, y and time), plus a 1-in-10 sample of human sessions. These are deleted when the audit is closed.
- **Keep customers apart.** Every session belongs to one customer. Customer-facing reads always filter by the customer of the secret key (`Store.session/sessions` take `customer_id` first); another customer's session is a 404. Public keys only ingest, from the customer's allowed origins; secret keys only read. Shadow audits count only `live` sessions, never `lab` or `redteam` ones.
- **Flag, never ban.** Every output is a score plus human-readable reasons.
- **Honest metrics only.** Report catch rate at a fixed human false-positive rate (0.1%, 0.5%, 1%) on attacker families held out of training, with bootstrap 95% intervals, humans grouped by source so one person is never on both sides of a split. A rate below 1/n with n held-out humans is "not measurable", never a number. Never report plain accuracy. Weak labels stay experimental until checked on real data. scikit-learn only for now (no PyTorch).
- **Scoped red-teaming.** The red-team runner may only touch targets with a valid signed scope file. There must be no flag or code path that skips this check. `redteam.scope.load_scope` is the only way to get a scope; the guard routes every request, the governor rate-limits and logs every action, and a STOP file or Ctrl+C stops all agents within 5 seconds. The demo signing key is committed and may only authorize localhost. The standalone zoo scripts stay local-only (`zoo/common.py: check_target`).
- **Code.** Python 3.11, type hints, ruff and pytest. Keep dependencies small. No secrets in code; use `.env` with a `.env.example`.
- **Document, guard, test.** Whatever we build: carefully document every line of code, write strong guardrails, and write lots of tests, both unit and integrated. In practice: a docstring on every module (purpose and guardrails), class and function; comments explaining why on every non-obvious line; infrastructure code and scripts commented line by line, with a runbook. Every feature ships with unit tests, at least one end-to-end integration test, and tests proving its guardrails hold (refusals, limits, privacy).
- **Copy.** User-facing copy (reports, emails, UI text) uses plain English and no em dashes.
