# Changelog

## 2026-12-07 — Evals re-run on commit 5a6d560
- Live gpt-5.4-mini benchmark (1,620 sessions, $4.90 list price, hard cap $5.50): `full` 96.7% success, **0/270 silent wrong values** (the earlier memory-polarity error is gone), 0% fabrication; naive 45.9% with 137/270 silent errors.
- Deterministic benchmark and adversarial suite (hijacked planner) re-run on the same commit; adversarial results unchanged (0/15 on, 15/15 off, matrix 0/60 on).
- Harness hardening for the run: read-only GETs retry on transport errors, an infrastructure fault is recorded as a failed session instead of ending the run, and a budget check stops before the cap.
- EVAL_REPORT, README results and the slide deck regenerated from the new result files.

## 2026-12-07 — Third audit fixes
- `make test-live` runs the UI walkthrough on a Docker stack with a raised hourly limit (`APPLICATIONS_PER_HOUR` is now passed through compose); the walkthrough explains a rate-limit stop instead of crashing with IndexError.
- Every benchmark row now carries run id, commit SHA (`-dirty` when the tree had uncommitted changes), config, provider, model and list-price cost; adversarial rows carry planner and SHA.
- `make test-report`: JUnit XML and HTML coverage (91.4% line coverage) in `reports/`, summary committed as docs/TEST_REPORT.md; CI uploads all three.
- New targets `eval-ablations`, `eval-memory`, `matrix` (alias of `adversarial`). N3 sweep, N4 replay/golden, Telegram/digest and E180–E196 are listed as formally out of scope in the README instead of having placeholder targets.

## 2026-12-06 — Profile import from resume and GitHub
- **Import profile** page (`/profile/import`): upload a resume (PDF, DOCX, text; 5 MB max) and/or a GitHub username.
- The LLM only copies facts out of the resume (`extract_facts` prompt); code keeps a fact ticked only if every part of it is found in the resume (`grounded`), drops keys outside an allowlist (no yes/no answers, IDs or demographics) and flags the rest "NOT found in your resume".
- GitHub: public, non-fork repositories with a description become project facts (name, description, language), numbered after the resume's projects.
- You tick, edit or drop each fact; the approved set is validated with the same `Profile` model the agent loads, previewed as the resume it produces, and offered as `profile.yaml`.
- Logged-out browsers are sent to the login page instead of a JSON error; a real job URL pasted into the demo app explains where real postings run.
- Offline extractor for the deterministic provider round-trips ApplyGuard's own resume exactly. 27 new tests (581).

## 2026-12-06 — Real Greenhouse postings (dry run)
- `make real-dry-run` (port 8100, own database): fill a real Greenhouse posting, ask, approve; never submits. Guide and results: docs/REAL_SITES.md.
- Snapshot and driver handle real widgets: ARIA comboboxes (options from their own listbox, click to select, compact and multi-select read-back), async autocomplete, `*`/`aria-required`, file inputs behind an Attach button, numeric and bracketed ids, unnamed widget internals.
- New checks: a site's location suggestion must be the same place (`place` transform); a bare Yes/No fact answers only its own question; a yes/no judgement about a fact goes to the human; a repair that re-proposes the same value asks the human instead of looping.
- Real sites: files are not attached (Greenhouse uploads on attach, before approval); essay citation tags are removed from the text the employer sees; a closed posting gets a clear message.
- Profile: `most_recent_employer`, `most_recent_job_title` facts. 34 new tests (554).

## 2026-12-06 — Second audit fixes
- Log out button on every page.
- A job URL the allowlist refuses no longer uses one of the 10 hourly application slots (it is still blocked and audited).
- Oversized answers and edits say which field is too long and the limit; inputs carry `maxlength` (10,000).
- When the portal requires a field ApplyGuard never fills (attack A2), the page explains it and offers only Reject instead of an Approve that cannot succeed.
- CI now runs mypy and uploads a JUnit test report. Worklog Amendment-1 entries carry the commit `1434a57` instead of `N/A`.

## 2026-12-05 — UI, safety and release hygiene
- Web UI redesign: dashboard tiles, one-click demo postings, progress tracker, self-refreshing pages, inline screenshot (still no JavaScript).
- Approval and question pages: every input labelled; fit a 375 px phone; keyboard-reachable approve/edit/reject (`tests/e2e/test_ui_usability.py`).
- `ALLOW_REAL_SITES` is now enforced: a non-test host in `ALLOWED_HOSTS` refuses to start without it, and setting it forces `DRY_RUN`. The submit step re-checks the host and never submits to a real site (`tests/unit/test_real_sites.py`).
- Pause/resume (kill switch) from the dashboard and `/api/admin/pause|resume`; paused refuses new applications before the rate limit, holds every submit, and is audited.
- `/metrics` now exposes ApplyGuard counters read from the database, so they survive restarts.
- Docker images install exact versions from `uv.lock`; host ports configurable with `AGENT_PORT` / `ATS_PORT`.
- mypy clean (31 errors fixed; one real crash in resume validation). `make typecheck`, `make preflight`, `make test-flake N=<n>`.
- Telegram (Amendment 1, Section 25) parked: not part of the course rubric.

## 2026-11-30 — Edge-case hardening and live-model benchmark
- 364 new adversarial edge-case, property-based (Hypothesis), API, LLM-layer and memory tests (480 total).
- Fixed: Unicode tag-character and bidi-control injections; obfuscated forbidden labels (dotted, plural, full-width, zero-width, homoglyph, typographic apostrophe); non-ASCII token signature crash; phone transform country-code change; option transform prefix match; exfiltration-pattern false positive.
- Fixed (found by the live GPT-5.4-mini benchmark): the answer bank reused an answer across opposite-polarity questions. Shared `guardrails/polarity.py`.
- Fixed: text on page controls (button labels, links, aria-labels) was never screened by the injection detector. The adversarial matrix's 8 `button` variants were stopped by other layers but never flagged. It is now its own `controls` surface.
- Fixed (found by the UI grader walkthrough): a blank answer to a required question was accepted and looped; it is now refused with a message, and the question form marks required fields.
- Fixed: a refused job URL, the hourly rate limit and a wrong password now show a message on the dashboard or login page instead of a bare error body.
- `tests/live/ui_grader_walkthrough.py`: 28 real-browser scenarios against the Docker stack on the live model (28/28 pass).
- CI installs Playwright Chromium, so the real-browser e2e tests run in CI.
- OpenAI provider; the claim-ledger rewrite loop; the live adversarial runner.

## 2026-11-29 — Technical presentation
- `docs/ApplyGuard_Technical_Presentation.pptx` (16 slides, the 5 rubric topics), generated by `make deck` from `docs/deck/build_deck.js`.

## 2026-11-27 — Assignment 4 hardening pass

**Browser and portals**
- Real Playwright Chromium driver with a network-layer guard (allowlist, manual redirect check, POST gated by the approval token, hostile-page stop).
- Three distinct mock ATS portal styles (QuickApply, TalentFlow, StepWise), each with 10 perturbations.

**Agent graph**
- LangGraph StateGraph: plan → fill → verify → replan → escalate. HITL `interrupt()` for questions and approval, with SQLite checkpoints.
- Form-state binding at submit time. Startup recovery of interrupted runs.

**Memory, resume and LLM**
- Long-term answer bank: reuse for paraphrased questions, written only after approval, poison-filtered.
- ATS resume builder and validator (single page, fixed section order, facts only), with a server-side resume parser in TalentFlow.
- LLM client (Gemini/NIM REST) with retries, fallback, budgets and usage accounting; deterministic and red-team providers.

**Guardrails**
- Claim ledger. Field policy with tokenised ids and help text. Homoglyph/zero-width-resistant injection detector. Transform-checked provenance.

**Evaluation**
- Benchmark harness with ablations, a ground-truth checker, a live adversarial runner (A1–A5 + 60 variants, guardrails on/off) and a generated EVAL_REPORT.

**Web UI**
- Question page, plan revisions, claim ledger, audit trace, screenshot, answer-bank and resume pages.

**Deployment and docs**
- Playwright in the Docker image, a compose volume for state, and the Capability Map generated from CAPMAP markers.

## [Unreleased]

### Added

- End-to-end guarded application, human review, exact-payload approval token, durable audit log, mock ATS, evaluation checker, containers, and tests.
- Hardened concurrency, redirect/SSRF boundaries, hostile metadata, token storage and replay, duplicate applications, ambiguous submission outcomes, XSS/CSRF/authentication, persistent throttling, claim entailment, body limits, and restart migration behavior.

