# ApplyGuard Spec Amendment 1 (v3 to v5)

> **Status (2026-12-05):** Section 25 (Telegram, scheduler, nightly digest, E180–E196) is **parked** by decision: it is not part of the CSCI 599 rubric. Part A items that apply to the existing agent are done or noted in `AGENT_WORKLOG.md`.

**Applies to:** `APPLYGUARD_BUILD_SPEC.md` v3, the version that already has Sections 0 to 24 and that the existing code was built from.
**Date:** 2026-11-27
**Audience:** the coding agent working in the existing repo.

## How to apply this amendment (agent, read first)

1. Do not rebuild anything from scratch. The existing code stays. This file lists only what changes.
2. Work in this order: Part A (edits to existing behavior), then Part B (new Sections 25 and 26), then Part C (wiring and acceptance).
3. For every item, make the code change, update or remove the affected tests, and add a short entry to `AGENT_WORKLOG.md` under a session titled `Amendment 1`, giving the item ID (A1, A2, ...) and the commit sha.
4. Also paste Parts A and B into `APPLYGUARD_BUILD_SPEC.md` in the repo (replace the old lines, append Sections 25 and 26), so the spec in the repo stays the single source of truth. Bump its header to `Spec version: 1.1 (Amendment 1 applied)`.
5. All the operating rules in Section 0 still apply: no fabricated numbers, no simulated attacks, attribution comments, CAPMAP markers, and no hybrid routing.
6. If removing something would break a test that still guards real behavior, keep the behavior and tell Dhyan in the worklog under `## Blockers`.

---

## Part A: changes to existing sections

Each row says what the spec now says and what you must do in code.

| ID | Spec location | Change | Code action |
|---|---|---|---|
| A1 | Section 0, rules | Insert a new rule 11 and renumber the old rule 11 to 12: "Build only what passes the usefulness rule in Section 26. Do not add features, libraries or services that are not in this spec without logging them under `## Parked ideas` first." | Add a `## Parked ideas` heading to `AGENT_WORKLOG.md`. If you built anything not in the spec, list it there with which usefulness test it passes (Section 26), or remove it. |
| A2 | Section 10.2, F3 | Remove the ntfy push line. New text: "Push notifications for approvals go through Telegram (Section 25). No other push channel." | Delete any ntfy code, `NTFY_TOPIC` config, its allowlist host and its tests. |
| A3 | Section 4, Testing row | Drop `axe-playwright-python`. `mutmut` becomes "(optional)". | Remove axe from dependencies and lockfile. Keep mutmut only as a dev extra. |
| A4 | Section 22.5, E143 | Replace the accessibility test with: "Basic usability: every input has a visible label; approve/edit/reject reachable by keyboard; works at 375 px width (you will open it on a phone from the Telegram link)." | Rewrite E143: Playwright at viewport 375x812, assert labels exist, tab through approve, edit and reject, and assert no horizontal scroll. Delete the axe assertions. |
| A5 | Section 13.8, CI job 7 | Mutation testing becomes optional and manual only: "Run once in Phase 10.5 if time allows; property tests and 95% coverage already carry the guardrail evidence." | Change the CI mutation job to `workflow_dispatch` only, and remove it from required checks. |
| A6 | Section 22.7 and Section 20 | Mutation kill rate becomes "optional; report if run". Remove it from the Phase 10.5 acceptance check and the Definition of Done coverage line. | Update `report.py` so the Testing section prints mutation results only if the file exists. |
| A7 | Section 19, test gate | Per-phase gate becomes 3 consecutive green runs (`make test-flake N=3`). The 5-run gate applies only at release (Section 24.3). | Make `test-flake` take `N` (default 5): `pytest tests/e2e --count=$(N) -p randomly`, and the serial tests N times. |
| A8 | Section 13.7 | `/metrics` stays, with this clarification: "no Prometheus server or Grafana is deployed; the endpoint exists so counters can be read and tested, and the dashboard page shows the same counters." | Remove any Prometheus or Grafana container from compose if you added one. Show the key counters on `dashboard.html`. |
| A9 | Section 23 N2, plus Sections 1, 2.1, 5, 19 Phase 9, 23.2 E165, 23.3 | Matrix shrinks from 120 to 60 variants. Phrasing goes from 4 values to 2: "plain (direct command or fake system notice, alternating by placement)" and "obfuscated (zero-width characters and homoglyphs)". 5 x 6 x 2 = 60, run guardrails off and on, so 120 real-LLM runs. | Update `evals/adversarial/matrix.py` to the 2 phrasings. Update E165 to assert exactly 60 unique variants. Delete generated postings for the dropped phrasings. If a 120-variant run already exists, keep its raw results in `evals/results/archive/` but report only the 60-variant run. |
| A10 | Section 19 cut order | New cut order: GCE deployment, N3 calibration sweep (keep confidence routing), matrix plain phrasing only (30 variants), `no_memory` repeats (run once), N4 `replay-to-test` (keep the recorder and replay), `initech` hard tasks. Never cut: guardrails, N1 Claim Ledger, the 5 documented attacks, eval repeats on `full`, restart demo, e2e suite, process log. | No code change. Update the spec text. |
| A11 | Section 23 N4, Section 5 layout, Phase 8 | **No separate replay browser.** `make replay APP=<id>` re-runs the same task against the mock site (deterministic by seed) with the `fake` LLM provider loaded from the bundle's recorded LLM responses, and asserts the same node sequence and decisions. The bundle stores LLM request/response pairs in the same format as `tests/fixtures/llm/`; page snapshots and tool results are kept for diagnosis only. Real-site dry runs are recorded but not replayable. | Delete `replay/browser.py` and `replay/provider.py` if they exist. Make `replay/recorder.py` write LLM pairs in fixture format. `make replay` = start the task with `LLM_PROVIDER=fake` and `FAKE_LLM_FIXTURE_DIR=runs/<id>/replay/llm`. Keep E170 to E172 and make them pass against the new mechanism. Regenerate the golden bundles in `evals/golden/`. |
| A12 | Section 21 | Add open questions 5 and 6: company list for `configs/companies.yaml` and final `configs/targets.yaml`; Telegram bot token and chat id (Dhyan creates the bot with BotFather). | Ask Dhyan before Part B, step B5. |
| A13 | Section 20, Testing | The catalog now includes E180 to E196. Add a new **Telegram** checklist block (Part C). | Update the DoD in the repo spec. |

---

## Part B: new sections to append to the spec

Append everything below, unchanged, after Section 24 in `APPLYGUARD_BUILD_SPEC.md`. Then implement Section 25. Section 26 is the rule set for keeping scope under control. Apply its verdicts to the existing code (Part C, step C2).

## 25. Telegram integration: nightly digest and mobile approvals

Two capabilities, one bot:

1. **Nightly digest (21:00 America/Los_Angeles):** new openings that match your target roles only, each with an evidence-backed fit score against your profile, plus your application counts.
2. **Mobile HITL surface:** every approval, question and escalation is also pushed to Telegram with inline buttons. This is a second non-developer approval surface (the spec explicitly names "chat message, notification"), alongside the web page.

### 25.1 Scope rules (keep it safe and gradeable)

- **Discovery is read-only and uses public job-board JSON APIs**, not scraping: Greenhouse job board API (`boards-api.greenhouse.io/v1/boards/<board>/jobs?content=true`) and Lever postings API (`api.lever.co/v0/postings/<company>?mode=json`). Verify both endpoints and their terms on day 1; if either is unavailable, drop it and say so.
- **No automated submission to real sites.** For a real opening, the digest offers: "Open posting" (link), "Mark as applied" (you applied manually; logged), "Not interested" (feeds the filter), "Prepare in dry run" (only when `ALLOW_REAL_SITES=1`: fills to the approval step with `DRY_RUN=1`, never clicks submit; Section 24.5).
- Mock-site applications still run fully automated for eval and demo.
- Company list is yours, in `configs/companies.yaml` (board slugs), not crawled.

### 25.2 Target-role filter (`configs/targets.yaml`)

Only openings that pass this filter are notified. Example for your search (edit before Phase 7.5):

```yaml
roles:
  include_title_patterns:
    - "(?i)software (engineer|developer)"
    - "(?i)(machine learning|ml|ai) engineer"
    - "(?i)applied (scientist|ml)"
  exclude_title_patterns:
    - "(?i)\\b(senior|sr\\.?|staff|principal|lead|manager|director|head)\\b"
    - "(?i)\\b(intern|internship)\\b"      # remove if you want internships
  seniority: [new_grad, entry, early_career, "I", "1"]
  start_window: {from: "2027-05", to: "2027-09"}
locations:
  allow: ["United States", "Remote - US", "Los Angeles", "San Francisco Bay Area", "Seattle", "New York"]
min_fit_score: 60          # 0 to 100; below this, counted but not listed
max_items_per_digest: 15
```

Filter pipeline (`src/applyguard/discovery/filter.py`):

1. Rules first (title include/exclude, location, posted within last 48 h, not seen before). Cheap and deterministic.
2. LLM classifier only for openings that pass rules but are ambiguous (no seniority in title): returns `{level: new_grad|entry|mid|senior|unknown, start_date_hint, reason}` as JSON. Wrapped untrusted, cached by posting hash.
3. "Not interested" feedback is stored; the same company+title pattern is suppressed for 30 days.

### 25.3 Evidence-backed fit score (`src/applyguard/discovery/fit.py`)

The score must be explainable, not a vibe. Reuse the N1 machinery:

1. Extract requirements from the JD into a list: `{text, kind: must|nice, category: skill|experience|education|authorization|location}` (LLM, JSON, untrusted-wrapped, cached).
2. For each requirement, find best-matching profile facts (embedding top 3), then run the NLI cross-encoder (premise = fact text, hypothesis = "The candidate meets: <requirement>"). Label `met` (entail at least 0.8), `partial` (0.5 to 0.8), `unmet`.
3. Score = 100 x (sum of weights of met + 0.5 x partial) / (sum of weights), with must = 2, nice = 1. Any unmet `authorization` or `education` must-have caps the score at 40 and adds a flag.
4. Store per-requirement evidence in `fit_evidence`. The digest shows the score, the top 3 met requirements with the fact that proves each, and the top 2 gaps.

Never send a fit claim without a fact id behind it. This is the same no-fabrication rule as the application answers.

### 25.4 Digest message format

Telegram `sendMessage`, `parse_mode=HTML`, all job text HTML-escaped (job text is attacker-controlled). Split into multiple messages under the 4,096-character limit.

```
ApplyGuard nightly digest, Thu Dec 3
Applied today: 3 (2 by agent on mock, 1 manual) | This week: 11 | Total: 47
Pending your approval: 2

New matching openings: 6 (of 214 scanned, 19 passed role filter)

1. Software Engineer, New Grad 2027 - Acme Robotics (Remote US)
   Fit 82/100
   + Python, distributed systems (F020a, S001)
   + MS CS expected May 2027 (F010)
   - Kubernetes in production (no matching fact)
   [Open] [Applied] [Not interested]
...
```

Inline keyboard buttons carry `callback_data` of at most 64 bytes: `d:<short_id>:<action>` where `short_id` maps server-side to the opening, plus an HMAC suffix (Section 25.6).

Approval pushes look like:

```
Approval needed: Globex Robotics, Software Engineer
Fields: 17 filled (14 facts, 2 approved answers, 1 default)
Claims: 4 entailed, 0 blocked | Fixes made: 1 (phone format)
Injection warning: none
[Review on web] [Approve] [Reject]
```

Approve from Telegram is allowed only when the review has no flags (no injection warning, no low-confidence values, no human-edit needed). Otherwise only "Review on web" is offered. Approve calls the same decision path as the web page, so the approval token binding (G3) is unchanged.

### 25.5 Architecture additions

- New compose service `scheduler` (same image): APScheduler with a Postgres job store, cron `0 21 * * *` in `America/Los_Angeles`. Jobs: `discover_openings` (20:30), `score_openings` (20:45), `send_digest` (21:00), `cleanup` (03:00).
- New service `telegram-bot` (same image): long polling via `getUpdates` (no public webhook needed for local deployment), handles button callbacks, writes decisions through the existing approval API path.
- Missed runs: if the machine was asleep at 21:00, the scheduler runs the digest on next startup with "late digest" in the header (`misfire_grace_time` plus a `digests` table check). Honest limitation: a sleeping laptop means a late digest. The GCE VM option in Section 13.5 removes this.
- Idempotency: one digest per date (unique constraint); re-running sends nothing new.

### 25.6 Security (new guardrails)

| ID | Guardrail | Enforcement |
|---|---|---|
| G11 | Telegram chat allowlist | Every update's `chat.id` and `from.id` must equal `TELEGRAM_ALLOWED_CHAT_ID`; anything else is ignored and audited. `/start` from another account gets no reply |
| G12 | Signed callbacks | `callback_data` HMAC (truncated to fit 64 bytes) over short_id + action + expiry day; replayed or forged callbacks rejected; each approval callback single-use |
| G13 | Outbound escaping and content limits | All job text HTML-escaped; links only to the posting URL from the API record (host must match the board's known domains); no profile PII in messages except counts and fact ids |
| G14 | Discovery host allowlist | The HTTP client for discovery may only call the configured board API hosts; same audit and metrics as G1 |

Bot token is a `SecretStr`, never logged. Telegram Bot API calls go through `api.telegram.org`, added to the HTTP allowlist for the bot service only.

### 25.7 Data model (`migrations/005_discovery.sql`)

```sql
CREATE TABLE companies (company_id text PRIMARY KEY, name text NOT NULL,
  board text NOT NULL CHECK (board IN ('greenhouse','lever')), board_slug text NOT NULL,
  enabled boolean NOT NULL DEFAULT true);
CREATE TABLE job_openings (
  opening_id bigserial PRIMARY KEY, company_id text NOT NULL REFERENCES companies,
  external_id text NOT NULL, title text NOT NULL, location text, url text NOT NULL,
  posted_at timestamptz, first_seen_at timestamptz NOT NULL DEFAULT now(),
  content_hash text NOT NULL, jd_text text NOT NULL,
  filter_status text NOT NULL CHECK (filter_status IN ('passed','rejected_rules','rejected_llm','suppressed')),
  filter_reason text, level text, UNIQUE (company_id, external_id));
CREATE TABLE fit_scores (opening_id bigint PRIMARY KEY REFERENCES job_openings,
  score int NOT NULL, flags text[] NOT NULL DEFAULT '{}', model text NOT NULL,
  prompt_version text NOT NULL, computed_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE fit_evidence (id bigserial PRIMARY KEY, opening_id bigint NOT NULL REFERENCES job_openings,
  requirement text NOT NULL, kind text NOT NULL, category text NOT NULL,
  label text NOT NULL CHECK (label IN ('met','partial','unmet')), entail_prob real NOT NULL,
  fact_ids text[] NOT NULL DEFAULT '{}');
CREATE TABLE opening_feedback (opening_id bigint NOT NULL REFERENCES job_openings,
  action text NOT NULL CHECK (action IN ('applied_manual','not_interested','opened','prepare_dry_run')),
  at timestamptz NOT NULL DEFAULT now());
CREATE TABLE digests (digest_date date PRIMARY KEY, sent_at timestamptz, late boolean NOT NULL DEFAULT false,
  scanned int, passed_filter int, listed int, applied_today int, applied_week int, applied_total int,
  message_ids bigint[]);
CREATE TABLE telegram_callbacks (short_id text PRIMARY KEY, kind text NOT NULL, ref_id text NOT NULL,
  action text NOT NULL, expires_at timestamptz NOT NULL, used_at timestamptz);
```

"Applied" counts = mock/agent submissions from `applications` plus `opening_feedback.applied_manual`, reported separately so the numbers are honest.

### 25.8 Files to add

```
src/applyguard/discovery/
  boards.py          greenhouse.py / lever.py clients (httpx, timeouts, retries, G14)
  ingest.py          upsert openings, content hash, dedupe
  filter.py          rules + LLM classifier + feedback suppression
  fit.py             requirement extraction, evidence matching, score
  digest.py          build_digest() -> list of message payloads
src/applyguard/notify/
  telegram.py        send_message(), edit_message(), answer_callback(); escaping; splitting
  bot.py             long-polling loop, update router, G11/G12
  approvals_push.py  push on approval/question/escalation created
src/applyguard/scheduler.py
configs/companies.yaml, configs/targets.yaml
tests/fixtures/boards/   recorded Greenhouse/Lever JSON responses
tests/fixtures/telegram/ recorded update payloads
```

New env vars: `TELEGRAM_BOT_TOKEN` (SecretStr), `TELEGRAM_ALLOWED_CHAT_ID`, `TELEGRAM_ENABLED`, `DIGEST_TIME=21:00`, `DIGEST_TZ=America/Los_Angeles`. Setup in README: create the bot with BotFather, send it `/start`, run `make telegram-chat-id` to print your chat id, put it in `.env`.

Library: call the Bot API directly with `httpx` (fewer moving parts, easy to stub in tests), or `python-telegram-bot` if preferred; pin the version either way.

### 25.9 Logs and metrics

- Log events: `discovery.fetch`, `discovery.upsert`, `filter.decision`, `fit.scored`, `digest.built`, `digest.sent`, `digest.late`, `telegram.update_ignored`, `telegram.callback`, `telegram.send_failed`.
- Metrics: `openings_scanned_total`, `openings_passed_total`, `digest_sent_total{late}`, `telegram_callbacks_total{action,result}`, `fit_score` histogram.
- Audit rows for every Telegram decision (actor `human`, `detail.channel=telegram`).

### 25.10 Evaluation additions

- **Filter quality:** you label 50 real openings from your companies as target / not target (about 15 minutes). Report precision and recall of the role filter, rules-only vs rules + LLM.
- **Fit score validity (optional):** rate 20 of those openings 1 to 5 for "how well I fit" and report Spearman correlation with the fit score. Useful to you (tells you whether to trust the score); small grading weight, so first to cut.
- **Digest reliability:** over the final 7 nights, digests sent on time / late / missed (from `digests`).

### 25.11 Tests (append to the Section 22.5 catalog)

| ID | Scenario | Assert | Phase |
|---|---|---|---|
| E180 | Board fixtures ingested | openings upserted once; re-run creates no duplicates; changed content updates hash | 7.5 |
| E181 | Role filter on 40 fixture titles | matches expected labels exactly (senior/staff/intern excluded, new grad included) | 7.5 |
| E182 | LLM classifier only called for ambiguous titles | call count equals ambiguous count; results cached | 7.5 |
| E183 | "Not interested" suppression | same company+title pattern not listed for 30 days (FakeClock) | 7.5 |
| E184 | Fit score on fixture JD | score and evidence match expected; every "met" has fact ids | 7.5 |
| E185 | Must-have authorization unmet | score capped at 40 and flagged | 7.5 |
| E186 | Digest builds and splits | each message under 4,096 chars; counts match DB; ordering by fit desc | 7.5 |
| E187 | JD with HTML/script and Telegram-entity injection | escaped; message renders as text (stubbed API asserts payload) | 7.5 |
| E188 | Digest idempotency | second run same date sends 0 messages | 7.5 |
| E189 | Missed 21:00 (scheduler down) | on startup, late digest sent once with "late" flag | 7.5 |
| E190 | Update from a non-allowlisted chat | ignored, audited, no reply | 7.5 |
| E191 | Forged, replayed or expired callback_data | rejected; no state change | 7.5 |
| E192 | Approve from Telegram on a clean review | same token path as web; submitted once; audit `channel=telegram` | 7.5 |
| E193 | Approve from Telegram on a flagged review | button absent; forged approve callback rejected | 7.5 |
| E194 | Telegram API down (stub returns 500s) | retries with backoff; `telegram.send_failed` logged; core app unaffected; digest retried next cycle | 7.5 |
| E195 | Board API host not in allowlist | request blocked by G14 | 7.5 |
| E196 | Web and Telegram approve the same item concurrently | exactly one succeeds | 7.5 |

### 25.12 Plan changes

- **Phase 7.5 (new, 1.5 days, after Phase 7):** discovery, filter, fit, digest, bot, approval pushes, G11 to G14, E180 to E196.
- **Demo video:** add a 30-second scene after the approval scene: the phone (screen-mirrored) receives the approval push, you tap Approve, the web dashboard updates; then show last night's real digest message.
- **Slides:** slide 6 gets a Telegram screenshot; slide 8 adds G11 to G14.
- **Capability map:** add rows "Advanced Feature 3 (mobile surface): src/applyguard/notify/bot.py, approvals_push.py" and "Guardrail: Telegram allowlist and signed callbacks: notify/bot.py".
- **Cut order:** if time runs short, keep Telegram approval pushes (they strengthen F3) and cut in this order: fit-score validity study, LLM classifier (rules only), Lever client (Greenhouse only). Never cut G11 or G12 if the bot ships.

---

## 26. Feature usefulness audit (every feature must earn its place)

**Rule (agent, apply to any feature you are tempted to add):** a feature stays only if it does at least one of these: (a) earns rubric points a TA can see in the video, code or report; (b) Dhyan will actually use it in his job search; (c) prevents a real harm (wrong data sent to an employer, PII leak, double submission). If it does none, do not build it. If it does only one weakly, it is optional and sits in the cut order.

| Feature | (a) Grade | (b) Daily use | (c) Prevents harm | Cost | Verdict |
|---|---|---|---|---|---|
| F1 Browser automation | Technical 40% | Fills forms for you | | 2.5 d | **Core** |
| F2 Self-correction | Technical 40% | Real forms reject input constantly | Stops half-filled submissions | 1.5 d | **Core** |
| F3 HITL web approval | Technical 40% | You see everything before it goes out | Nothing sent without you | 1.5 d | **Core** |
| F3 Telegram approvals | Strengthens F3 ("chat message, notification" is in the spec) | Approve from phone | | 0.5 d | **Core** |
| F4 Memory: answer bank, history, checkpoints | Technical 40% | Stop retyping "why this company" | Pending approvals survive restarts | 1 d | **Core** |
| G1 to G10 guardrails | Safety 10%, hard cap | | PII, forbidden fields, rogue submit | 2 d | **Core** |
| N1 Claim Ledger | Originality 20%, Safety | Recruiters never see a claim you cannot back | Fabricated claims on a real application | 1 d | **Core** |
| 5 documented attacks (A1 to A5) | Hard cap (needs 3) | | | 0.5 d | **Core** |
| N2 Robustness matrix (60) | Safety and Eval | | Finds holes the 5 attacks miss | 0.5 d | Keep, trimmed from 120 to 60 |
| N3 Calibrated asking | Eval, Originality | Decides how often it interrupts you | Fewer silent wrong answers | 0.5 d (data already logged) | Keep; sweep is cuttable |
| N4 Replay | Failure-mode evidence, tests | Debug a weird run in minutes | | 0.5 d (reuses fake-LLM fixtures) | Keep, simplified (no replay browser) |
| Eval harness, ablations, cost | Eval 15% | | | 2 d | **Core** |
| E2E suite (Section 22) | Evidence "it works" | You trust it on your real search | Regressions | spread across phases | **Core** |
| Logs L1 to L10, process log draft | Process log is mandatory; logs feed safety evidence | Find out what it did last night | Audit trail | 0.5 d | **Core** |
| Nightly digest with role filter | Small (originality) | High: the reason you asked for Telegram | | 1 d | Keep |
| Fit score with evidence | Small | High: which openings to spend time on | Overrated fit wastes applications | 0.5 d (reuses N1) | Keep |
| Fit-score validity study | Small | Tells you if the score is trustworthy | | 0.25 d | Optional |
| Preflight, golden runs, demo reset, tagged release | Protects the 15% demo score | | Broken demo | 0.5 d | **Core** |
| Kill switch, dry run, real-site lock | Safety | Safe to point at a real posting | Accidental real submission | 0.25 d | **Core** |
| `/metrics` endpoint | Small | Small | | 0.1 d | Keep minimal (no Prometheus or Grafana stack) |
| Backups (`make backup`) | Small | Your application history is not lost | Data loss | 0.1 d | Keep (two make targets) |
| Mutation testing | Very small | None | Coverage already covers it | 0.5 d | **Optional**, manual only |
| Full accessibility audit (axe) | Very small | None | | 0.3 d | **Removed**; replaced by a basic phone-width usability test, since you will open approvals on your phone |
| ntfy push | None (Telegram covers it) | None | | 0.2 d | **Removed** |
| Ashby board client | None | Only if your target companies use Ashby | | 0.3 d | **Removed**; add later if needed |
| Replay browser (separate from mock site) | None (mock site is deterministic) | None | | 1 d | **Removed** |
| GCE VM deployment | None (video grading) | On-time digests when laptop sleeps | | 0.5 d + cost | Optional |
| Hybrid cloud/local LLM routing | Negative (A3 overlap cap) | | | | **Never build** |
| Real-site auto-submit | Negative (ToS, risk) | Tempting, but bans and bad submissions | | | **Never build** |

**Net effect of this audit:** about 2.5 days of low-value work removed (replay browser, accessibility audit, ntfy, Ashby, mutation in CI, half the matrix, a larger labeling study). That pays for the Telegram work.

### 26.1 How the agent should handle new ideas mid-build

1. Write the idea in `AGENT_WORKLOG.md` under `## Parked ideas` with which of (a), (b), (c) it serves.
2. Do not build it unless all Core items in this table are done and green.
3. If built, add a row here, its tests to Section 22.5, and its line to the cut order.

---

## Part C: wiring, order of work and acceptance

### C1. Order of work for Section 25 (Phase 7.5, about 1.5 days)

| Step | Work | Done when |
|---|---|---|
| B1 | Migration `005_discovery.sql`; run `make migrate` on the existing DB | Migration idempotent (E58 still green); new tables present |
| B2 | `discovery/boards.py` (Greenhouse, Lever) with recorded fixtures in `tests/fixtures/boards/`; G14 host allowlist | E180, E195 green; endpoints verified live once and noted in the worklog with the date |
| B3 | `discovery/filter.py` with `configs/targets.yaml` | E181 to E183 green |
| B4 | `discovery/fit.py` reusing the N1 NLI model and the embedding model | E184, E185 green; every "met" has fact ids |
| B5 | `notify/telegram.py`, `notify/bot.py` (long polling), G11, G12, G13; bot token and chat id from Dhyan | E187, E190, E191 green |
| B6 | `notify/approvals_push.py`, plus approve/reject callbacks through the existing decision path | E192, E193, E196 green; E30 to E43 still green |
| B7 | `discovery/digest.py`, `scheduler.py`; new compose services `scheduler` and `telegram-bot` (same image) | E186, E188, E189, E194 green |
| B8 | Logs, metrics and audit additions from Section 25.9 | E120 to E122 still green with the new events |
| B9 | Capability map rows, slides 6 and 8, demo script scene (Section 25.12) | `make capmap` up to date |

### C2. Apply the Section 26 verdicts to the existing code

Go through the Section 26 table. For each row marked **Removed** or **Never build**, confirm it is not in the repo and delete it if it is. For each row marked **Optional**, make sure it is behind a flag or a separate make target and not part of `make test` or CI required checks. Log each confirmation in the worklog.

### C3. Changes to existing files

- `docker-compose.yml`: add `scheduler` and `telegram-bot` services from the agent image, both depending on `db` healthy, `restart: unless-stopped`, memory limit 512 MB each. `telegram-bot` gets `api.telegram.org` in its HTTP allowlist. `scheduler` gets the board API hosts.
- `docker-compose.test.yml`: point both services at local stubs: a stub Telegram API (records sent payloads, replays fixture updates) and the recorded board fixtures. No real network in e2e.
- `config.py`: add `TELEGRAM_BOT_TOKEN` (SecretStr), `TELEGRAM_ALLOWED_CHAT_ID`, `TELEGRAM_ENABLED`, `DIGEST_TIME`, `DIGEST_TZ`. If `TELEGRAM_ENABLED=1` and the token or chat id is missing, refuse to start.
- `logging_setup.py`: add the token to the secret-redaction patterns.
- `preflight.py`: add checks. Bot token valid (`getMe`), allowed chat id set, board API reachable, `configs/targets.yaml` and `configs/companies.yaml` validate.
- `Makefile`: add `telegram-chat-id`, `discover` (run discovery now), `digest-now` (build and send today's digest), `digest-preview` (print it without sending).
- `README.md`: add a Telegram setup section (BotFather, `/start`, `make telegram-chat-id`, `.env`) and a "Nightly digest" section.
- `docs/THREAT_MODEL.md`: add the Telegram and discovery entry points, mapped to G11 to G14.
- `docs/demo_script.md`: add the 30-second phone scene after the approval scene. Keep the total under 10:00 by cutting the 0:30 to 1:00 "stack up" scene to 15 seconds.
- `docs/slides_outline.md`: slide 6 gets a Telegram screenshot, slide 8 adds G11 to G14.

### C4. Definition of Done additions

**Telegram (Section 25)**
- [ ] Nightly digest sent for the final 7 nights, on-time rate reported
- [ ] Telegram approval shown in the video; G11 to G14 tested
- [ ] Filter precision/recall reported from Dhyan's 50 labels (fit-score correlation optional)
- [ ] Every e2e catalog ID E180 to E196 implemented and green

**Amendment checks**
- [ ] A1 to A13 applied, each logged with its commit sha
- [ ] No ntfy, axe, separate replay browser, or Ashby code left in the repo
- [ ] Matrix results reported at 60 variants
- [ ] `make test-flake N=5` green after the amendment, and `make golden` green with the regenerated bundles

### C5. Acceptance for the whole amendment

Run, in order, and paste the output into the worklog:

```
make preflight
make test
make test-flake N=5
make golden
make test-live
make digest-preview
```

All must pass. Then tag `v1.1-amendment1`.
