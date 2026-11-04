PY ?= .venv/bin/python

.PHONY: demo-redteam clean-demo test lint

# Full red-team flow against our own demo game, offline. Writes runs/demo/report.html.
demo-redteam:
	$(PY) -m redteam.demo

clean-demo:
	rm -rf runs/demo

test:
	$(PY) -m pytest

lint:
	$(PY) -m ruff check .
