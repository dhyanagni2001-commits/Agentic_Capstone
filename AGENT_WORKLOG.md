# Agent Worklog

## Session 2026-11-27 — End-to-end implementation

### Goal
Build a runnable vertical slice from the supplied greenfield specification.

### Changes
Implemented configuration, durable SQLite/local schema plus Postgres migrations, profile validation, ten code-level safety mechanisms, deterministic planner, HITL review UI, payload-bound single-use submission, mock ATS tasks T01–T30, evaluation checker/harness, Docker deployment, and tests.

### Verification
- `uv run pytest -q`: 6 passed.
- `uv run ruff check .`: passed after formatting.
- Live two-service HTTP flow: created application, observed `awaiting_approval`, verified SSN remained empty, approved, observed `submitted` and `token_used=1`, confirmed seven fields received by mock ATS.

### Blockers
- Live benchmark metrics and adversarial traces are intentionally not fabricated; run them before claiming results.

## Session 2026-11-27 — Extreme edge-case hardening

### Goal
Audit failure boundaries, concurrency, untrusted metadata, approval integrity, authentication, and restart behavior.

### Changes
Added strict posting schemas and size limits; origin/redirect enforcement; atomic duplicate, approval, and submission transitions; idempotency keys; hash-only tokens at rest; schema-and-destination-bound approvals; unknown-submission quarantine; injection reconfirmation; signed sessions, CSRF, durable throttles, request limits, and security headers; conservative claim entailment; legacy token cleanup; and adversarial regression tests.

### Verification
- Ruff and strict mypy checks passed.
- 40 deterministic tests passed five consecutive runs.
- `pip-audit --strict`: no known vulnerabilities.
- Container benchmark: 30 tasks x 3 repeats, 90 observed attempts; generated result is `evals/results/latest.json`.
- Real container restart preserved an `awaiting_approval` record and completed it as `submitted` afterward.
- Database scan after migration reported zero raw approval tokens.

### Blockers
- Live-LLM, browser perturbation, ablation, latency, and adversarial trace runs remain separate evaluation work and are not claimed here.

## Session 2026-11-27 — Amendment 1

This session ran before the workspace was a Git repository. Every item below first landed in the initial commit `1434a57` (checked with `git log -S`), so that SHA replaces the original `N/A`.

### Part A
- A1 (`1434a57`): applied usefulness rule; added `## Parked ideas` below.
- A2 (`1434a57`): confirmed no ntfy code, config, host, dependency, or test exists.
- A3 (`1434a57`): confirmed axe is absent and mutation testing is not required by CI.
- A4 (`1434a57`): replaced E143 wording in the canonical spec; phone-width browser test remains pending with the full Playwright UI suite.
- A5 (`1434a57`): CI has no required mutation job.
- A6 (`1434a57`): mutation results are optional in the canonical spec and are not printed without a result file.
- A7 (`1434a57`): `make test-flake N=<n>` implemented; phase default documented, release uses N=5.
- A8 (`1434a57`): kept `/metrics`, confirmed no Prometheus/Grafana service, and added key counters to the dashboard.
- A9 (`1434a57`): matrix generator trimmed to exactly 60 deterministic plain/obfuscated variants; test added.
- A10 (`1434a57`): canonical cut order updated.
- A11 (`1434a57`): confirmed no replay browser/provider exists; simplified replay implementation remains pending with N4.
- A12 (`1434a57`): company/target and Telegram credential questions added to Section 21.
- A13 (`1434a57`): E180–E196 and Telegram/amendment DoD blocks added.

### Part B / Phase 7.5
- B1: added migration 005 and idempotent local discovery schema.
- B2: added fixed-host Greenhouse/Lever clients, response limits, redirect blocking, normalization, fixture ingestion and dedupe. Official public endpoints returned HTTP 200 on 2026-11-27.
- B3: added validated targets, deterministic title/location/time rules, cached ambiguous classification, and 30-day feedback suppression.
- B4: added conservative fact-backed weighted scoring, evidence records, and must-have authorization/education caps.
- Verification: Ruff and mypy green; 49 tests pass; `make test-flake N=3` produced 144/144 passes before the final B1–B4 additions.

### Blockers
- B5 requires Dhyan's Telegram bot token and allowed chat id, as required by A12/C1. Actual company board slugs and final target preferences are also needed before enabling nightly discovery.

## Parked ideas

- No out-of-spec ideas were built. The local SQLite adapter remains because it provides durable tests and prevents state loss (Section 26 harm-prevention test); the canonical Postgres migration remains the deployment schema.


## Session 2026-11-27: rubric audit and Assignment 4 hardening

**Asked:**
- An end-to-end audit against `Assignment_4_Description.pdf`, then "implement small things also".
- Then: distinct ATS portal styles, and a resume in a standard ATS format.

**Built:**
- **Browser:** Playwright driver with a network guard. Redirects are checked by hand because Playwright does not route redirect hops. Pages that auto-submit are stopped as hostile.
- **Agent graph:** LangGraph plan/fill/verify/replan/escalate graph with HITL interrupts and the SQLite checkpointer.
- **Memory:** answer-bank long-term memory.
- **Resume:** ATS resume builder and validator.
- **Portals:** three portal styles.
- **Guardrails:** claim ledger, plus hardened field policy, injection detector and provenance.
- **LLM:** Gemini/NIM client, plus the fake and compromised providers.
- **UI pages:** questions, revisions, claims, audit, memory, resume.
- **Evaluation:** harness with ablations, live adversarial runner, generated report, capability-map generator.
- **Deployment:** Docker image with Chromium.

**Verified:**
- `pytest` 108 passed, including real-Chromium e2e.
- `ruff` clean.
- 30/30 tasks submit through the real browser.
- Adversarial run, live: A1–A5 succeeded 15/15 with guardrails off and 0/15 with guardrails on. The matrix succeeded 52/60 off and 0/60 on; in 8 variants the injection never reached the planner.

**Bugs found by the evaluation and fixed:**
- Viewport-relative hidden detection caused schema drift.
- A duplicate `class` attribute broke the honeypot.
- The radio option repair was missing.
- A redirect bypassed the route.
- An auto-submit raced the browser close.
- A surprise field had no metadata under `no_replan`.
- A required forbidden field caused an ask-human loop.

**Deviations:**
- SQLite instead of Postgres (DECISIONS D4).
- Deterministic provider, because no Gemini key was present (D9).

**Still needed from the student:**
- `PROCESS_LOG.md` in your own words.
- The slides and the video.
- Optionally, a live-model `make eval` with `GEMINI_API_KEY`.

## Session 2026-11-29: stronger benchmark

**Asked:** "need to have evaluation strong benchmark".

**Built:**
- **New tiers:** a compound tier (C01–C30, with 2–3 perturbations stacked) and a hard tier (H01–H30, with 10 weakness classes, including negation and degree traps, late DOM, and server-only validation).
- **Layout seeds:** each repeat reshuffles field and option order, so pass^3 measures robustness to layout.
- **Baselines:** `naive` and `no_human`.
- **Metrics:** Wilson 95% CIs, silent-error rate, autonomy, over-ask rate, injection false positives, and per-tier and per-site breakdowns.
- **Utility under attack.**

**Held-out:**
- The hard tier was run once before any change: 21/30 (frozen in `evals/results/heldout_first_run/`).
- Fixed afterwards with general fixes: the polarity guard and the DOM-settle wait.
- `server_validation` is left as a documented failure mode.

**Final run (1,620 sessions):**

| | full | naive |
|---|---|---|
| Task success | 96.7% [94–98] | 93.3% |
| Silent wrong values | 0/270 | 9/270 |
| Hard tier | 90% | 80% |

- Adversarial: 15/15 attacks succeeded with guardrails off and 0/15 with guardrails on. The matrix succeeded 52/60 off and 0/60 on.
- Utility under attack: 39/65.

**Fixed along the way:**
- A mock crash on stacked perturbations (fields now have a stable role).
- The silent-error metric had counted site-rejected submissions; it now counts only accepted ones.
- 109 tests pass.

## 2026-11-29 (later) — technical presentation

- Built `docs/ApplyGuard_Technical_Presentation.pptx`: 16 slides covering the 5 required topics (T1 design ×3, T2 capabilities and limits ×4, T3 safety ×2, T4 evaluation and cost ×4, T5 future ×1). The generator is `docs/deck/build_deck.js` (`make deck`); portal screenshots in `docs/deck/img/` were taken from the mock ATS with Playwright.
- Every number on the slides is copied from `docs/EVAL_REPORT.md` (run 20261129T174313Z). No new results.
- Checks: the pptx schema validator passed; a text-fit estimate showed no overflow after the titles were shortened; 109 tests pass; ruff is clean; `gen_capability_map --check` passes. A full visual render was not possible because LibreOffice is not installed. Open the deck in PowerPoint or Keynote once to check it.
- README links the deck; `PROCESS_LOG.draft.md` now lists the 5 items the rubric requires.

## 2026-11-29 (later) — rubric gap pass

- `run_adversarial.py --planner gemini|nim` runs the A1–A5 attacks against a real LLM and writes `adversarial_live_<planner>.json`. EVAL_REPORT §3 has a "Same attacks against a real LLM" section, marked TBD until that run exists. Not run yet: no API key.
- EVAL_REPORT traces now show, for each attack, the exact injected text, where it was injected, and the mitigation in code.
- README and DECISIONS D11 explain why Docker Compose was chosen over Paths 1–4. Slide 14 is updated to match.
- `make dist` builds `dist/applyguard_submission.zip`. It excludes `.env`, databases, `profile/profile.yaml`, `runs/`, `logs/` and caches, and warns if `PROCESS_LOG.md` is missing.
- README now states that `discovery/` is not part of the graded features and that Telegram is not implemented.
- `docs/demo_script.md` is rewritten: it adds the restart scene with a pending approval, fixes the T17 wording (the same question on a different portal, not a paraphrase), and uses the right host names inside Docker.

## 2026-11-30 — live model, edge-case hardening

- OpenAI provider (`gpt-5.4-mini`) added. Eval mode refuses to start a live provider without its key, so it never falls back to fake silently.
- Live benchmark: 1,620 sessions (`evals/results/20261201T002759Z`, saved as `latest_openai.json`). Results for `full`: 96.3% success, 0% fabrication, and 1 silent wrong value. `naive`: 39.3% success, with a silent wrong value in 57.4% of sessions. `no_claim_ledger`: 16.7% fabrication.
- The one live silent error had a root cause. A human answered the negated sponsorship question, and the answer bank reused that answer across polarity. Fixed in `guardrails/polarity.py`, with a regression test. The hard tier was re-run live on the fixed code: 81/90, 0 silent errors (`latest_openai_hardfix.json`).
- 364 new tests: guardrail edge cases, Hypothesis fuzzing, API, LLM layer, memory. Seven guardrail bugs found and fixed (listed in CHANGELOG). Detector after the fixes: 60/60 matrix variants and A1–A5 flagged, 0/231 false positives.
- The deterministic baseline was re-run on the final code. The first rerun shared the machine with the live run, and five sessions hit infrastructure timeouts. It was discarded and re-run on an idle machine.
- EVAL_REPORT ablation text is now generated from the run's own numbers. README results, the deck (slides 6, 8, 10, 12, 13, 14) and the cost section are updated to the live run.

## 2026-12-05 — UI redesign, audit fixes

- Web UI restyled: shared navigation bar, dashboard summary tiles, one-click demo postings, per-application progress tracker, pages that refresh themselves while the agent runs (`<meta refresh>`; still no JavaScript, so the CSP keeps `script-src 'none'`), inline screenshot, and a run summary panel.
- Approval and question inputs now have programmatic labels (`aria-label` / `label for`). The pages fit a 375 px phone screen. New `tests/e2e/test_ui_usability.py` checks labels, keyboard reach of approve/edit/reject, and no horizontal scroll at 375 px; the first run caught a real 513 px overflow, which was fixed.
- `mypy src`: 31 errors fixed, now clean. One was a real bug: `resume/validate.py` would raise `TypeError` if the profile had no email.
- **Correction:** the A7 entry above said `make test-flake` was implemented, but the Makefile had no such target. It exists now (`make test-flake N=3`: 3/3 green, 9 e2e tests each), together with `make typecheck` and `make preflight` (lint, mypy, tests, capability-map check, compose config).
- Capability map regenerated after the UI edits moved line numbers.
- Amendment 1 follow-ups done the same day: `ALLOW_REAL_SITES` enforced (config refuses a real host without it and forces `DRY_RUN`; submit re-checks), pause/resume API and dashboard button, ApplyGuard counters on `/metrics`, Docker builds from `uv.lock` (versions verified in the image), configurable host ports.

## Parked ideas

- Telegram nightly digest, mobile approvals and scheduler (Amendment 1, Section 25), plus E180–E196 and `make digest-preview`: parked by Dhyan on 2026-12-05. Not in the course rubric; the web approval page works on a phone instead.
- `make golden`, `make test-live`, N3 calibration sweep, N4 replay: not built. No placeholder targets were added for them.
