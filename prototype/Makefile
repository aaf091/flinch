PY ?= .venv/bin/python

.PHONY: demo-redteam clean-demo eval-data eval test lint

# Full red-team flow against our own demo game, offline. Writes runs/demo/report.html.
demo-redteam:
	$(PY) -m redteam.demo

clean-demo:
	rm -rf runs/demo

# Labeled attacker sessions (zoo and simulated agents) for evaluation, added to the main database (~10 minutes).
eval-data:
	$(PY) -m redteam.demo --plan examples/plan.eval.yaml --db data/flinch.db --no-report

# Leave-one-attacker-family-out evaluation: writes reports/eval-<date>.md and ROC SVGs.
eval:
	$(PY) -m detector.evaluate

test:
	$(PY) -m pytest

lint:
	$(PY) -m ruff check .
