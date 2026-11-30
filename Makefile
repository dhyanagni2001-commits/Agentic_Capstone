.PHONY: dist deck
.PHONY: deck install test lint format run mock up down eval adversarial report capmap resume e2e check
install:
	uv sync --extra dev --extra eval && uv run playwright install chromium
test:
	uv run pytest -q
e2e:
	uv run pytest -q tests/e2e
lint:
	uv run ruff check . && uv run ruff format --check .
format:
	uv run ruff format .
run:
	uv run uvicorn applyguard.api.main:app --port 8000
mock:
	APP_ENV=eval uv run uvicorn mock_ats.app:app --port 9000
up:
	docker compose up --build -d
down:
	docker compose down
eval:
	uv run python -m evals.harness --ats-url http://localhost:9000 --repeats 3
adversarial:
	uv run python -m evals.adversarial.run_adversarial --ats-url http://localhost:9000 --trials 3
report:
	uv run python -m evals.report
capmap:
	uv run python scripts/gen_capability_map.py
resume:
	uv run python -m applyguard.resume
deck:
	cd docs/deck && npm install --no-save --silent pptxgenjs@3 && node build_deck.js
dist:
	uv run python scripts/make_dist.py
check: lint test
	uv run python scripts/gen_capability_map.py --check
