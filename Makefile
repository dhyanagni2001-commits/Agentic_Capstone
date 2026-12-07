.PHONY: dist deck
.PHONY: deck real-dry-run test-report test-live eval-ablations eval-memory matrix install test lint format run mock up down eval adversarial report capmap resume e2e check typecheck preflight test-flake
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
typecheck:
	uv run mypy src
# Release gate: everything a clean clone must pass before a tag.
preflight: lint typecheck test
	uv run python scripts/gen_capability_map.py --check
	docker compose config -q
# Flake gate: run the real-browser e2e suite N times in a row (default 5); the first failure stops it.
N ?= 5
test-flake:
	@for i in $$(seq 1 $(N)); do echo "== e2e run $$i/$(N)"; uv run pytest -q tests/e2e || exit 1; done; echo "e2e green $(N)/$(N) runs"
# Real Greenhouse postings, dry run only: fills the form and stops at your approval; nothing is ever submitted.
# Separate database and port (8100), so the Docker demo on 8000 is untouched. Uses the fake persona unless PROFILE_PATH is set.
REAL_HOSTS ?= ["job-boards.greenhouse.io","job-boards.cdn.greenhouse.io","boards.greenhouse.io","api-geocode-earth-proxy.greenhouse.io"]
real-dry-run:
	mkdir -p runs/real && ALLOWED_HOSTS='$(REAL_HOSTS)' ALLOW_REAL_SITES=true DATABASE_URL=sqlite:///runs/real/real_dry_run.db RUNS_DIR=runs/real KILL_SWITCH_FILE=runs/real/STOP uv run uvicorn applyguard.api.main:app --port 8100
# Test evidence: JUnit XML + HTML/XML coverage in reports/ (gitignored), summary committed as docs/TEST_REPORT.md.
test-report:
	mkdir -p reports && uv run pytest -q -p no:randomly --junitxml=reports/junit.xml --cov=applyguard --cov-report=term --cov-report=xml:reports/coverage.xml --cov-report=html:reports/coverage
	uv run python scripts/test_report.py
# Grader walkthrough of the real UI in Docker (live LLM from .env). It starts more than the default 10 applications
# per hour, so the test stack runs with a higher limit; `docker compose up -d` afterwards restores the default.
test-live:
	APPLICATIONS_PER_HOUR=200 docker compose up --build -d --wait
	uv run python tests/live/ui_grader_walkthrough.py
# Benchmark subsets (need `make mock` running; PROVIDER=openai for the live model, default fake = deterministic, no key).
PROVIDER ?= fake
eval-ablations:
	uv run python -m evals.harness --ats-url http://localhost:9000 --repeats 3 --provider $(PROVIDER) --configs full no_replan no_memory no_claim_ledger
eval-memory:
	uv run python -m evals.harness --ats-url http://localhost:9000 --repeats 3 --provider $(PROVIDER) --configs full no_memory --tasks T16 T17 T18
# The 60-variant injection matrix runs inside the adversarial suite (A1-A5 on/off, matrix, utility under attack).
matrix: adversarial
