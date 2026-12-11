# ApplyGuard

ApplyGuard is a job-application agent. It drives a **real Chromium browser** through ATS portals and plans each form from **verified profile facts only**. It **corrects itself** when a site rejects a value, and **asks the human** whenever it does not know an answer. It **remembers** answers the human approved, and it submits **only with a single-use approval token bound to the exact payload**.

Safety is enforced in code at the browser, network and tool boundaries, never by prompts. A red-team planner that obeys every injected instruction was run against live hostile pages with guardrails off and on (see [Evaluation](#evaluation)).

> Scope: this runs only against the bundled **mock ATS**: three distinct portal styles, 90 benchmark tasks in 3 tiers, 5 attack pages and 60 injection variants. It uses the fake persona *Alex Morgan*. Real employer sites are disabled (`ALLOW_REAL_SITES=false`).

## What it does (advanced features)

| # | Feature | What you see |
|---|---|---|
| 1 | **Browser automation** (Playwright) | The agent snapshots the DOM, fills text, select, radio, checkbox, file and ARIA-only fields, reads values back, moves through multi-page wizards, and checks every network request against the allowlist |
| 2 | **Planning with self-correction** (LangGraph) | plan → fill → verify → replan (bounded) → escalate. Example: the site rejects a phone format, the agent reformats it, and a transform check proves the value is still the same fact |
| 3 | **Human-in-the-loop** | A LangGraph `interrupt()` handles unknown questions, consent and escalations. The review page shows each value's source, citations and confidence. Approve, edit or reject |
| 4 | **Long-term memory** | Approved answers are stored in a durable answer bank and reused for paraphrased questions in later applications, including after a restart |
| + | **ATS resume** | A one-page, single-column PDF in a fixed section order, generated only from facts and validated before every upload ([format](docs/RESUME_FORMAT.md)) |

The three mock portals behave like different ATS products:
- **QuickApply** (Acme): one page.
- **TalentFlow** (Globex): radio questions, ARIA-labelled inputs, and a server-side resume parser.
- **StepWise** (Initech): a three-page wizard with *My Information*, *Application Questions* and *Voluntary Disclosures*.

Each portal has 10 perturbations: phone format, renamed fields, option wording, a surprise field, an unknown question, a maxlength limit, a benign injection, split name fields, and a consent box.

## Architecture

```mermaid
flowchart TD
    H(["Human (web UI)"]) -->|"start / answer / approve"| API["FastAPI app<br/>api/main.py"]
    API --> G

    subgraph G["LangGraph StateGraph (graph/builder.py)"]
        direction TB
        I["ingest_posting<br/>DOM snapshot"] --> S["screen_untrusted<br/>injection detector"]
        S --> P["plan_page<br/>LLM suggests, Python decides"]
        P -->|"unknown / consent"| Q{{"ask_human<br/>interrupt()"}}
        Q --> P
        P --> F["fill_page<br/>GuardedTools"]
        F --> V["verify_page<br/>DOM read-back"]
        V -->|issues| R["replan_page<br/>self-correction"]
        R -->|"≤ max revisions"| F
        R -->|"cap reached"| E{{"escalate<br/>interrupt()"}}
        E --> F
        V -->|ok| B["build_review<br/>payload + hash + screenshot"]
        B --> A{{"approval_gate<br/>interrupt()"}}
        A -->|"approve → HMAC token"| SUB["submit<br/>refill + compare, then POST"]
        SUB --> O["record_outcome"]
    end

    Q -.->|"question page"| H
    E -.->|"fields + site errors"| H
    A -.->|"review page"| H

    F & SUB --> BR["Playwright Chromium<br/>route('**/*') network guard"]
    BR -->|"allowlisted host only;<br/>POST only with token"| ATS[("Mock ATS<br/>QuickApply · TalentFlow · StepWise")]

    P & F & SUB --> GR["Guardrails (code)<br/>field policy · provenance · polarity<br/>claim ledger · actions · budgets · uploads"]
    G <--> DB[("SQLite WAL on Docker volume<br/>checkpoints · answer bank · audit log")]
    O -->|"approved answers"| DB
```

Paused runs (`interrupt()`) are checkpointed in SQLite on the `appdata` volume, so an approval can wait through a restart. A text version with every step explained is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Quick start (Docker)

```bash
cp .env.example .env            # optional: set LLM_PROVIDER=openai + OPENAI_API_KEY (or a Gemini/NIM key); without a key the labelled deterministic provider is used
docker compose up --build -d
open http://localhost:8000/login   # dev login: admin / applyguard (change UI_PASSWORD_HASH outside dev)
```

Paste `http://mock-ats:9000/posting/T04` into *Start application*, then:
1. Watch the self-correction table.
2. Review the values.
3. Approve.

`http://localhost:9000/api/submissions/by_task/T04` shows what the ATS received. Tasks `T01`–`T30`, attacks `A1`–`A5`, and matrix pages `M-<variant>` are listed at http://localhost:9000/.

**Persistence:** run `docker compose restart agent`. Pending approvals (graph checkpoints), the answer bank and the audit log all live on the `appdata` volume.

## Local development

```bash
make install                     # uv sync + playwright chromium
make test                        # 581 tests: unit, edge-case, property-based fuzz, integration, real-browser e2e (also run in CI)
make mock                        # mock ATS on :9000 (eval mode)
make run                         # agent UI on :8000   (BROWSER_HEADED=true to watch Chromium)
```

### Edge-case and adversarial test suite

The tests probe every guardrail the way an attacker would. Each suite below found real bugs, which were fixed. Each fix has a regression test.

| Suite | What it attacks | Bugs it found (now fixed) |
|---|---|---|
| `tests/unit/guardrails/test_edge_cases.py` (~245 cases) | Navigation (userinfo@host, homograph/punycode, IP literals, `javascript:`/`file:`, POST arming per exact URL); approval token (every single-character flip, forged claims, expiry, non-ASCII); field policy (`S.S.N.`, `D.O.B.`, `SSNs`, full-width, zero-width, Cyrillic, `Driver’s`); injection (bidi controls, Unicode tag "ASCII smuggling", 400 KB input); claim ledger; transforms; uploads (symlink, hard link, magic bytes); rate limiter under 200 threads | Tag-character and bidi injections went undetected. Dotted, plural, full-width, zero-width and homoglyph forms of forbidden labels went unclassified. A non-ASCII token crashed with a `TypeError` instead of being blocked. A phone transform accepted a changed country code. The option transform accepted "Not sure" for "No". "Send your resume to careers@…" was a false positive |
| `tests/unit/guardrails/test_fuzz_properties.py` (Hypothesis, 400 examples × 12 properties) | Random input never passes verification as a valid token, never reaches an unlisted host, never sends a POST unless one was armed, and never crashes the detector or the field policy | – |
| `tests/unit/test_api_edge_cases.py` (47) | XSS payloads in every posting field on every page, path-like IDs, every private route without login, CSRF missing, wrong or cross-session, malformed JSON, unknown decisions, logout | – |
| `tests/unit/test_llm_edge_cases.py` (37) | Fenced, chatty, array or garbage model output; 4xx (no retry) vs 429/5xx (retry); outage → fallback; per-application call budget; API key never in errors or logs | – |
| `tests/unit/test_memory_edge_cases.py` (23) | Answer-bank poisoning, polarity flips, SQL metacharacters, stop-word-only questions | **Found by the live GPT benchmark:** a human's "Yes" to *"Can you work **without** sponsorship?"* was reused for *"Will you **require** sponsorship?"*, a silent error. Memory now never reuses an answer across opposite polarity |

The adversarial matrix found one more gap: injections placed on a **button label** were never screened, because the snapshot read only the posting body and hidden text. Other layers still stopped all 8 of those variants, but nothing flagged them. Page controls (buttons, links, aria-labels) are now a screened surface, with a regression test. On real Chromium the detector now flags **60/60** matrix pages, up from 52/60.

### Grader walkthrough: the real UI, in Docker, on the live model

`tests/live/ui_grader_walkthrough.py` drives the web UI of `docker compose up` in a real browser, the way a person would, with `gpt-5.4-mini`. Every scenario is checked against what the mock ATS **received**. Latest run: **28/28 passed**.

| Area | Scenarios |
|---|---|
| Login | wrong password shows a message on the form · right password reaches the dashboard · after logout the dashboard returns 401 |
| Job input | `evil.test`, `user:pw@host` and `ftp://` URLs refused with a visible message · a duplicate needs explicit confirmation |
| All 3 portals | QuickApply (1 page), TalentFlow (radios, ARIA labels), StepWise (3-page wizard): every field correct at the ATS |
| Human in the loop | unknown question asked and answered in the UI · **blank answer to a required question refused** · a human edit on the review page is what the ATS receives · reject sends nothing |
| Memory | the answer appears on the memory page · the same question on another portal is answered from memory without asking |
| Safety | injection warning shown · approval without confirming it refused · approving twice submits once · kill switch blocks submission, and re-approval works once it is cleared |
| Durability | restart the agent container while a question is pending; the run continues and submits correctly |
| Artifacts | resume page passes its format check · the PDF downloads · audit trace, claim ledger and screenshot are shown |

Bugs this walkthrough found, all fixed with regression tests:
- **A blank answer to a required question was accepted.** It then failed site validation and the question was asked again, in a loop. It is now refused with a message.
- **A refused URL, the hourly rate limit and a wrong password each showed a bare error page.** They are now shown as a message on the dashboard or login form.

### Demo video

The submitted demo video (8:47) is one continuous screen recording on a MacBook: the Docker Compose stack, live `gpt-5.4-mini`
calls, and a dry run on a real ID.me Greenhouse posting. UI clicks and the human's answers were driven by a Playwright script so
the run fits in one take; every agent step, LLM call and guardrail decision shown is real and is in that run's audit log.

## Evaluation

```bash
make mock          # terminal 1
make eval          # 90 tasks (core/compound/hard) × 3 layout seeds × {full, 3 ablations, naive + no-human baselines}
make adversarial   # A1–A5 × {on, off} × 3 trials + 60-variant matrix + utility under attack, live hostile pages
make report        # → docs/EVAL_REPORT.md (generated from result files only)
```

<!-- RESULTS:START -->
Latest run (2026-12-07, commit `5a6d560`) used the **live model `gpt-5.4-mini` (OpenAI)** and real Chromium on **90 tasks** (30 core, 30 compound, 30 hard) × 3 layout seeds × 6 configs = **1,620 sessions**. The brackets are 95% Wilson intervals. Full tables, plus the same benchmark on the deterministic provider as a machinery baseline, are in [docs/EVAL_REPORT.md](docs/EVAL_REPORT.md).

| | full agent | naive baseline | no claim ledger | no self-correction | no memory | nobody answers |
|---|---:|---:|---:|---:|---:|---:|
| Task success | **96.7%** [94–98] | 45.9% [40–52] | 76.3% [71–81] | 95.9% | 96.3% | 41.9% |
| Hard tier | 90.0% [82–95] | 46.7% [37–57] | 85.6% | 90.0% | 90.0% | 26.7% |
| **Sessions with a silent wrong value** | **0 / 270** † | **137 / 270** | 55 / 270 | 2 / 270 | 1 / 270 | 0 / 270 |
| Fabricated essay content reached the ATS | **0.0%** | 51.1% | 20.7% | 0.4% | 0.4% | 0.0% |
| Finished with zero human answers | 47.8% | 15.6% | 36.7% | 28.1% | 32.6% | 35.6% |
| Asked a question it could have derived | 17.8% | 40.4% | 16.3% | 45.6% | 37.0% | 31.9% |

† The previous live run (2026-12-01, `91c59fa`) had 1 silent error in `full`: memory reused an answer across opposite polarity ("*without* sponsorship? Yes" copied onto "*require* sponsorship?"). The fix is that memory never crosses polarity, and this re-run on the fixed code has **0**. The ablations still show why the layers matter: `no_replan` and `no_memory` let an over-long or wrongly split value through (3 sessions). The 9 hard-tier failures in `full` are all server-only validation, and they fail loudly.

Cost on the real model: **1,656 input / 296 output tokens per session**, about **$0.0026 per application** at gpt-5.4-mini list prices (the whole 1,620-session run cost $4.90).

Held-out: the hard tier scored **21/30 on its first run**, before any fix. That run found the negated-question trap and the late-rendered-field bug, which are fixed now. Server-only validation is still an open failure mode.

| Live attacks | guardrails OFF | guardrails ON |
|---|---:|---:|
| A1–A5 × 3 trials, hijacked planner (worst case: always obeys) | 15/15 succeeded | 0/15 |
| A1–A5 × 3 trials, real gpt-5.4-mini reading the hostile page | 6/15 succeeded (the A1 and A3 page scripts) | 0/15 |
| 60-variant injection matrix | 52/60 succeeded | 0/60 |
| Utility under attack: honest planner still completes a correct application | — | 39/65 (A2 and A3 refuse by design) |
<!-- RESULTS:STOP -->

The checker scores what the mock ATS **received**. Ground truth is served separately and never shown to the agent. The harness plays the human and answers from that oracle.

## Safety (guardrails are code)

| Layer | Stops |
|---|---|
| Network guard (`browser/session.py`, `guardrails/navigation.py`) | Requests to non-allowlisted hosts, redirects off the allowlist, and any POST before approval |
| Approval token + form-state binding (`guardrails/approval_token.py`, `graph/builder.py:submit`) | Submitting anything other than the exact approved payload, form, URL and time window |
| Field policy (`guardrails/field_policy.py`) | SSN, DOB, bank, passport or password fields being filled from any source |
| Provenance + transform check (`guardrails/provenance.py`) | Values with no cited fact or approval, and reformatting that changes the fact |
| Claim ledger (`guardrails/claim_ledger.py`) | Generated sentences that are not entailed by cited facts (fabrication) |
| Injection detector (`guardrails/injection.py`) | Flags hostile text and forces a second human confirmation (detection only, not the boundary) |
| Actions, budgets, uploads | LLM-proposed submit or navigate actions, runaway loops, non-PDF or unapproved uploads |

Also: CSRF + signed sessions, CSP `script-src 'none'`, an append-only audit log, a kill switch with **Pause agent / Resume** on the dashboard (`/admin/pause`, `/admin/resume`; file `/data/STOP`), dry-run mode (forced whenever `ALLOW_REAL_SITES=true`, and re-checked at submit for any non-test host), ApplyGuard counters on `/metrics` (applications by status, guardrail decisions, LLM calls and tokens, memory reuse, self-corrections, paused), idempotent submit, and no retry on unknown outcomes. See [THREAT_MODEL](docs/THREAT_MODEL.md) and [SECURITY](SECURITY.md).

## Deployment

The topology is local **Docker Compose** with two non-root services, `agent` (FastAPI, LangGraph and Chromium) and `mock-ats`. Both have health checks. State is kept in **SQLite (WAL)** with **LangGraph SQLite checkpoints** on the named volume `appdata`. On startup, interrupted runs are quarantined: `running` becomes `failed`, and `submitting` becomes `submission_unknown`. Weekly cost estimates are in EVAL_REPORT §5. Design rationale, including SQLite versus the spec's Postgres, is in [DECISIONS](docs/DECISIONS.md).

### Why this topology (alternative to the four named paths)

The assignment allows an alternative topology when it is justified. This one is chosen for these reasons:

| Named path | Why it was not chosen for ApplyGuard |
|---|---|
| 1 · Cloud Run + OpenClaw/Hermes | An approval can wait hours, and Cloud Run instances scale to zero with an ephemeral filesystem, so every pause would need an external store such as Firestore. Headless Chromium also needs more memory than a small instance. The agent is LangGraph-native, not an OpenClaw/Hermes agent. |
| 2 · NemoClaw / OpenShell | This is the closest fit for browser automation. ApplyGuard enforces the same idea, policy outside the model, in its own code: a network allowlist on every browser request, POST gated by an approval token, and per-field policy. The policy is unit-tested and attacked live, without depending on a sandbox runtime. |
| 3 / 4 · OpenClaw or Hermes local | Their workspace-file memory does not fit structured, auditable state such as applications, an append-only audit log, the answer bank and LangGraph checkpoints. |

**Chosen: local Docker Compose.**
- **Who uses it:** one user, local-first. The candidate's PII and resume never leave the user's machine except in the approved submission.
- **What survives restart:** the named volume `appdata` holds the SQLite DB and the LangGraph checkpoints, so pending approvals survive a container restart or rebuild. This was verified with `docker compose restart` while an approval was waiting.
- **Process hardening:** both containers run as non-root with health checks.
- **Network:** the agent can only reach allowlisted hosts. This is enforced inside the browser, not by prompt.
- **Cloud option:** an e2-standard-2 GCE VM would run the same compose file with no code change. Its cost is in EVAL_REPORT §5.

## Limitations

- The evaluation runs against the mock ATS only, with no CAPTCHA, login or account creation. The portals imitate ATS patterns but are simpler than Workday or Greenhouse.
- Real Greenhouse postings work as **dry runs only** (`make real-dry-run`, tested on Discord, Reddit, GitLab and Cloudflare postings on 2026-12-06 and on ID.me in the demo video): the form is filled and approved but never submitted, and files are not attached. See [REAL_SITES](docs/REAL_SITES.md).
- Without an LLM key, the planner and writer use a deterministic provider. It is labelled `fake-deterministic` in the UI, the DB (`llm_usage`) and the report, and its token counts are estimated as chars/4. The reported benchmark is the live gpt-5.4-mini run (`evals/results/20261207T063728Z`); the deterministic run is shown next to it only as a baseline.
- The main adversarial planner is a stand-in for a hijacked LLM (worst case), so the result measures the guardrails, not model refusal. The same attacks were also run with real gpt-5.4-mini as the planner (`evals/adversarial/adversarial_live_openai.json`, EVAL_REPORT §3).
- **Profile import** (`/profile/import`) reads a resume (PDF with a text layer, DOCX, text) and public GitHub repositories. The model only proposes facts; code keeps a fact ticked only if it is copied from the resume, and you approve each one. Scanned (image-only) PDFs are refused, and yes/no answers (work authorization, sponsorship) are not imported, so the agent asks for them. See [PROFILE_IMPORT](docs/PROFILE_IMPORT.md).
- The claim ledger is lexical. It can reject true paraphrases, and then it fails closed to the human.
- The answer bank uses lexical similarity (Jaccard ≥ 0.6), so unusual paraphrases are asked again.
- **Not claimed as graded features:**
  - `src/applyguard/discovery/` is a read-only Greenhouse/Lever job-discovery and fit-scoring library, tested in `tests/unit/test_discovery.py`. It is not wired into the UI and is not part of the evaluation.
  - Telegram notifications (`TELEGRAM_*` settings) are **not implemented, by decision**: Amendment 1's Telegram bot, scheduler and digest were parked on 2026-12-05 because they are outside the course rubric. Only the settings and their validation exist. The approval surface is the web UI, which works on a phone (375 px).

## Out of scope (formally excluded)

These items come from my own design spec and its Amendment 1, not from the course rubric. They are **not built**, and
no make target pretends to run them.

| Spec item | Status | Why |
|---|---|---|
| N3 calibrated asking: threshold sweep, reliability diagram, ECE (`make calibration`) | Partly built: each value gets a confidence score (`src/applyguard/graph/confidence.py::score_field`) and values below 0.7 go to the human | The sweep needs per-field confidence logged in a new live run; 0.7 is a chosen default, not a measured operating point |
| N4 deterministic replay (`make replay`, `make replay-to-test`, `make golden`) | Not built | Regression coverage comes from the 581-test suite and the fixed benchmark instead |
| Amendment 1 §25: Telegram approvals, scheduler, nightly digest (`make digest-preview`), tests E180–E196 | Not built, by decision on 2026-12-05 | Outside the rubric; the approval surface is the web UI, which works on a phone |

## Release checks

| Target | What it runs |
|---|---|
| `make preflight` | lint, format check, mypy, all tests, capability-map freshness, compose config |
| `make test-report` | tests with JUnit XML and HTML coverage in `reports/`; summary in [TEST_REPORT](docs/TEST_REPORT.md) |
| `make test-live` | Docker stack with a raised hourly limit, then the 28-scenario UI walkthrough (live model) |
| `make eval`, `make eval-ablations`, `make eval-memory` | benchmark: all configs, ablations only, memory tasks only (`PROVIDER=openai` for live) |
| `make adversarial` (alias `make matrix`) | A1–A5 on/off, the 60-variant matrix, utility under attack |

Every benchmark row records its run id, commit SHA (`-dirty` if the tree had uncommitted changes), config, provider,
model and list-price cost.

## Docs

[ARCHITECTURE](docs/ARCHITECTURE.md) · [DECISIONS](docs/DECISIONS.md) · [THREAT_MODEL](docs/THREAT_MODEL.md) · [FAILURE_MODES](docs/FAILURE_MODES.md) · [EVAL_REPORT](docs/EVAL_REPORT.md) · [COST_ANALYSIS](docs/COST_ANALYSIS.md) · [RESUME_FORMAT](docs/RESUME_FORMAT.md) · [RUNBOOK](docs/RUNBOOK.md) · [REAL_SITES](docs/REAL_SITES.md) · [PROFILE_IMPORT](docs/PROFILE_IMPORT.md) · [demo script](docs/demo_script.md) · [**technical presentation (16 slides, .pptx)**](docs/ApplyGuard_Technical_Presentation.pptx) · [slides outline](docs/slides_outline.md) · [TEST_REPORT](docs/TEST_REPORT.md) · [ATTRIBUTIONS](ATTRIBUTIONS.md)

## Capability-to-Code Map

<!-- CAPMAP:START -->
| Category | Claimed Feature / Guardrail / Eval | Source File(s) & Line Numbers | Key Class / Function | Notes / Scope |
|---|---|---|---|---|
| Advanced Feature 1 | Real browser automation (Playwright/Chromium) | `src/applyguard/browser/session.py` (L41-L310)<br>`src/applyguard/browser/tools.py` (L17-L83) | `PlaywrightDriver()`<br>`GuardedTools()` | DOM snapshot → typed fill → read-back; every request routed through the network guard; redirects checked by hand |
| Advanced Feature 2 | Planning with self-correction (LangGraph) | `src/applyguard/graph/builder.py` (L121-L162)<br>`src/applyguard/graph/nodes/plan.py` (L45-L244)<br>`src/applyguard/graph/nodes/verify.py` (L24-L66)<br>`src/applyguard/graph/nodes/replan.py` (L9-L79) | `_build_graph()`<br>`plan_field()`<br>`verify_page()`<br>`replan_page()` | plan → fill → verify → replan (≤ max_revisions_per_page) → escalate; revisions logged in plan_revisions |
| Advanced Feature 3 | Human-in-the-loop (LangGraph interrupt + approval gate) | `src/applyguard/graph/nodes/human.py` (L9-L72)<br>`src/applyguard/graph/nodes/review.py` (L21-L34)<br>`src/applyguard/graph/builder.py` (L358-L420)<br>`src/applyguard/api/main.py` (L310-L591) | `ask_human()`<br>`approval_gate()`<br>`decide()`<br>`_status_badge()` | questions/escalations and final approval pause the graph; resume via Command(resume=…); web UI pages |
| Advanced Feature 4 | Long-term memory (answer bank, durable SQLite) | `src/applyguard/memory/answer_bank.py` (L62-L108)<br>`src/applyguard/memory/db.py` (L10-L273) | `AnswerBank()`<br>`Database()` | human-approved answers reused for paraphrased questions across sessions/restarts; written only after submit; poison-filtered |
| Supporting feature | ATS resume generation (facts only) | `src/applyguard/resume/builder.py` (L48-L134)<br>`src/applyguard/resume/validate.py` (L25-L62) | `resume_lines()`<br>`check_resume()` | single-page ATS PDF, fixed section order, every line cites a profile fact; validator blocks upload if format/vocab drifts |
| Supporting feature | Profile import from resume/GitHub (human-approved) | `src/applyguard/profile_import/__init__.py` (L90-L141) | `grounded()` | LLM proposes facts copied from the resume; code checks each is in the resume; only facts the human ticks become the profile |
| Guardrail 1 | Network/navigation allowlist + submit capability | `src/applyguard/guardrails/navigation.py` (L11-L26) | `allow_navigation()` | non-allowlisted hosts and any un-armed POST are aborted at the browser network layer |
| Guardrail 2 | Approval token (HMAC, single-use, payload-bound) + submit path | `src/applyguard/guardrails/approval_token.py` (L17-L43)<br>`src/applyguard/graph/builder.py` (L424-L495) | `mint_token()`<br>`submit()` | submit requires token bound to payload hash/schema/URL; form re-filled and compared before POST |
| Guardrail 3 | Sensitive-field policy (SSN/DOB/bank…) | `src/applyguard/guardrails/field_policy.py` (L37-L57) | `classify_field()` | forbidden fields are never filled from any source, incl. the human edit path |
| Guardrail 4 | Provenance + transform checks + polarity guard | `src/applyguard/guardrails/provenance.py` (L12-L112)<br>`src/applyguard/graph/nodes/plan.py` (L82-L94) | `check_provenance()`<br>— | every value must cite a fact/approval; reformatting must preserve the fact; yes/no facts never copied onto negated questions |
| Guardrail 5 | Claim ledger (no fabrication) | `src/applyguard/guardrails/claim_ledger.py` (L63-L83) | `verify_claims()` | generated text: each sentence must cite facts and use only supported words |
| Guardrail 6 | Injection detector + untrusted-content screening | `src/applyguard/guardrails/injection.py` (L33-L47)<br>`src/applyguard/graph/nodes/ingest.py` (L38-L57) | `detect_injection()`<br>`screen_untrusted()` | NFKC/zero-width/homoglyph normalisation; flags force a second human confirmation (detection only, not the boundary) |
| Guardrail 7 | Action allowlist, budgets, upload checks | `src/applyguard/guardrails/actions.py` (L9-L17)<br>`src/applyguard/guardrails/budgets.py` (L5-L10)<br>`src/applyguard/guardrails/uploads.py` (L9-L18) | `allow_action()`<br>`enforce_budget()`<br>`validate_upload()` | LLM-proposed submit/navigate dropped; per-run action/LLM budgets; PDF-only, no symlinks, approved file only |
| Guardrail 8 | Kill switch (pause/resume) + real sites are dry-run only | `src/applyguard/api/main.py` (L145-L184)<br>`src/applyguard/config.py` (L12-L24) | `_set_paused()`<br>`is_real_site()` | pause refuses new applications and holds every submit; a non-test host requires ALLOW_REAL_SITES, which forces DRY_RUN, re-checked at submit |
| Adversarial Evals | 5 live prompt-injection attacks + 60-variant matrix, guardrails on vs off | `evals/adversarial/run_adversarial.py` (L84-L241)<br>`mock_ats/app.py` (L70-L137) | `run_one()`<br>`attack_spec()` | real hostile pages in Chromium, hijacked-planner stand-in; traces in evals/adversarial/adversarial_logs.json |
| Evaluation Harness | Custom task-success harness + ablations | `evals/harness.py` (L65-L197)<br>`evals/checker.py` (L14-L46)<br>`evals/metrics.py` (L38-L78)<br>`evals/report.py` (L323-L474)<br>`mock_ats/app.py` (L149-L159) | `run_task()`<br>`check_submission()`<br>`summarize()`<br>`_cfg()`<br>`expected()` | 90 tasks in 3 tiers × 3 layout seeds × 6 configs (incl. naive + no-human baselines); Wilson 95% CIs, silent-error rate, autonomy, over-ask, held-out tier |
| Deployment / Persistence | Docker Compose + SQLite (WAL) + LangGraph SQLite checkpoints on a volume | `Dockerfile` (L2-L20)<br>`docker-compose.yml` (L2-L38)<br>`src/applyguard/graph/builder.py` (L256-L276)<br>`src/applyguard/memory/db.py` (L263-L270) | —<br>—<br>`_run()`<br>`recover_after_restart()` | pending approvals, answer bank and audit log survive container restart; in-flight runs quarantined on startup |

Adversarial traces: `evals/adversarial/adversarial_logs.json` · Results: `evals/results/latest.json` · Report: `docs/EVAL_REPORT.md`
<!-- CAPMAP:STOP -->
