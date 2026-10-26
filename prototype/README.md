# Flinch — agent detection prototype

Detects whether a live session is driven by a **human**, a **script**, or an **AI agent**, from behavior inside the app. Same SDK and model work across environments (a game and a quiz here), which is the "general pipeline" claim in small form.

```
envs/ (game, quiz) ──► sdk/flinch.js ──► server/app.py (FastAPI + SQLite)
                                               │
       zoo/ (naive, humanized, LLM agent)      ├─► detector/features.py ─► detector/score.py ─► dashboard/
                                               └─► detector/train.py ─► data/model.joblib
```

## Quick start

Run everything from this `prototype/` folder.

```bash
pip install -r requirements.txt
python -m playwright install chromium
uvicorn server.app:app --reload --port 8000
```

- Dashboard: http://localhost:8000/dashboard/
- Game: http://localhost:8000/envs/game.html?label=human
- Quiz: http://localhost:8000/envs/quiz.html?label=human
- Add `&risk=1` to the game URL to show the live score under the arena (good for the demo).

The game is always 20 rounds and the quiz always 6 questions, for everyone. If groups played different lengths, session length alone would give away the label.

## Running it on a public URL

Before you share a tunnel link with strangers:

```bash
export FLINCH_ADMIN_TOKEN=$(openssl rand -hex 16)   # dashboard and relabeling now need this token
export FLINCH_ACCEPT_LABELS=1                        # keep 1 while collecting labeled data, 0 afterwards
```

- Each session gets a random write token when it starts, so a page can only add events to its own session.
- The dashboard asks for the admin token when the server requires one.
- `env` and tier names must be short lowercase names, batches are size-capped, and malformed events are dropped.
- Anyone with a link can still label their own session `human`. Only share labeled links with people you trust, and relabel from the dashboard API if needed.

## Collecting data

**Humans.** Send friends `/envs/game.html?label=human` and `/envs/quiz.html?label=human`. To reach people outside your network, expose the server with a tunnel (for example `cloudflared tunnel --url http://localhost:8000`). Tell players what's recorded (see Privacy).

**Bots (label `script`).**
```bash
python -m zoo.scripted_bots --tier naive --env game --n 20
python -m zoo.scripted_bots --tier humanized --env game --n 20
python -m zoo.scripted_bots --tier naive --env quiz --n 20
python -m zoo.scripted_bots --tier humanized --env quiz --n 20
```

**LLM agents (label `agent`).** Screenshot → model → one action → repeat, with no DOM access.
```bash
export ANTHROPIC_API_KEY=...                  # or --provider bedrock (AWS Activate credits)
export FLINCH_AGENT_MODEL=claude-sonnet-5-5  # any vision model
python -m zoo.llm_agent --env game --n 5 --pointer teleport
python -m zoo.llm_agent --env game --n 5 --pointer smooth     # evasive agent
python -m zoo.llm_agent --env quiz --n 5
```
Each agent step is one model call with a screenshot, so run a couple of sessions first to see real cost. Add other frameworks (browser-use, OpenAI's agents) as new tiers: anything that drives the page works, just load the URL with `label=agent`.

Every zoo session also records its tier (`naive`, `humanized`, `llm-teleport`, `llm-smooth`), so you can break results down per attacker type.

## Training

```bash
python -m detector.train                                  # all features, k-fold CV
python -m detector.train --behavior-only                  # without browser fingerprint flags
python -m detector.train --behavior-only --no-volume      # also without raw counts and duration
python -m detector.train --train-env game --test-env quiz # does it transfer across apps?
```
The API reloads `data/model.joblib` automatically. Before a model exists, `detector/score.py` uses transparent cold-start rules.

Training uses only sessions that reached the end of the game or quiz (`--include-incomplete` overrides this), so an agent that ran out of steps can't be spotted just for being short. Features that don't apply to a session, such as reaction times in the quiz, are missing (NaN) rather than 0, and the model handles that natively.

**Report the `--behavior-only` numbers.** Playwright sets `navigator.webdriver`, so fingerprint features make bots trivially detectable here, but real attackers patch that. Behavior-only accuracy is the honest number for a pitch.

**The cross-environment test** is the headline result for the "general pipeline" story: train on the game, test on the quiz. It trains only on features both environments have (30 of 40 today; reaction, decoy and challenge features are game-only, think-time is quiz-only), and prints which ones it left out.

## Latest smoke test (cold-start rules, no model)

Scripted bots only, run after the fixes in this version. The LLM-agent tiers need an API key and weren't re-run.

| Attacker | Result | Without the webdriver flag |
|---|---|---|
| Naive script, game | Caught (3 of 3) | Still caught: teleport clicks, superhuman reactions, failed live challenge |
| Naive script, quiz | Caught (2 of 2) | Still caught: teleport clicks |
| Humanized script, game | Passes as human (3 of 3) | Passes |
| Humanized script, quiz | Passes as human (2 of 2) | Passes |

An earlier version also caught the teleporting LLM agent and missed the smooth-pointer one. Rules catch lazy automation; evasive bots need the trained model, human data and active challenges. Getting the humanized and smooth-pointer rows right is the work.

## Active defenses already in place
- **Live challenge** (game): every session gets one "press K within 3 seconds" prompt before a random round between 5 and 17. It doesn't depend on the live score, so its result is a clean training feature. The humanized bot reads the key from the page and answers it, the way a real DOM-reading attacker would; the naive bot ignores it.
- **Honeypots**: an off-screen "Claim bonus reward" link (game) and a hidden form field (quiz) that only DOM-reading automation touches.
- **Decoys**: red circles mixed in at random; clicking them is logged.

## Embedding in another app
```html
<script src="https://YOUR-HOST/sdk/flinch.js"></script>
<script>
  Flinch.init({ env: "my-app", endpoint: "https://YOUR-HOST" });
  Flinch.track("question_shown");      // app-level stimuli improve the features
  Flinch.onScore((s) => { /* s.p.human, s.p.agent, s.action */ });
</script>
```

## Privacy
- Key **values** are never recorded, only a coarse class (letter, digit, space…). Quiz answers are not sent, only their length and timing.
- The model classifies **sessions** (human/script/agent), and builds no per-person identity template.
- Raw events are kept in `data/flinch.db` so the model can be retrained. Deleting them after scoring is planned for production, not built yet.
- Still get counsel to review before collecting from the public (GDPR, BIPA).

## Roadmap (not built)
Touch and mobile input, a Unity SDK, OS-level input agents, sequence models on raw trajectories, bot-farm graph analysis, multi-tenant API keys, a review console, raw-event retention limits.
