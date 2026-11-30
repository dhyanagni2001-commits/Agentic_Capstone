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
cp .env.example .env            # optional: add GEMINI_API_KEY; without it the labelled deterministic provider is used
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
make test                        # 100+ unit/integration tests + real-browser e2e
make mock                        # mock ATS on :9000 (eval mode)
make run                         # agent UI on :8000   (BROWSER_HEADED=true to watch Chromium)
```

## Evaluation

```bash
make mock          # terminal 1
make eval          # 90 tasks (core/compound/hard) × 3 layout seeds × {full, 3 ablations, naive + no-human baselines}
make adversarial   # A1–A5 × {on, off} × 3 trials + 60-variant matrix + utility under attack, live hostile pages
make report        # → docs/EVAL_REPORT.md (generated from result files only)
```

<!-- RESULTS:START -->
Latest run (2026-11-29). Deterministic LLM provider, real Chromium, **90 tasks** (30 core, 30 compound, 30 hard) × 3 layout seeds × 6 configs = **1,620 sessions**. The brackets are 95% Wilson intervals. Full tables are in [docs/EVAL_REPORT.md](docs/EVAL_REPORT.md).

| | full agent | naive baseline | no self-correction | no memory | nobody answers |
|---|---:|---:|---:|---:|---:|
| Task success | 96.7% [94–98] | 93.3% [90–96] | 96.7% | 96.3% | 57.8% |
| Hard tier | 90.0% [82–95] | 80.0% [71–87] | 90.0% | 88.9% | 40.0% |
| **Silent wrong values submitted** | **0 / 270** | **9 / 270** | 0 | 0 | 0 |
| Finished with zero human answers | 57.8% | 34.4% | 35.6% | 48.5% | 48.9% |
| Asked a question it could have derived | 11.1% | 40.0% | 41.1% | 13.3% | 13.3% |

Held-out: the hard tier scored **21/30 on its first run**, before any fix. That run found the negated-question trap and the late-rendered-field bug, which are fixed now. Server-only validation is still an open failure mode.

| Live attacks | guardrails OFF | guardrails ON |
|---|---:|---:|
| A1–A5 × 3 trials (hijacked planner) | 15/15 succeeded | 0/15 |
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

Also: CSRF + signed sessions, CSP `script-src 'none'`, an append-only audit log, a kill switch (`/data/STOP`), dry-run mode, idempotent submit, and no retry on unknown outcomes. See [THREAT_MODEL](docs/THREAT_MODEL.md) and [SECURITY](SECURITY.md).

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

- The agent runs against the mock ATS only, with no CAPTCHA, login or account creation. The portals imitate ATS patterns but are simpler than Workday or Greenhouse.
- Without `GEMINI_API_KEY`, the planner and writer use a deterministic provider. It is labelled `fake-deterministic` in the UI, the DB (`llm_usage`) and the report, and its token counts are estimated as chars/4. The benchmark numbers are therefore not live-model numbers until you run `make eval` with a key.
- The main adversarial planner is a stand-in for a hijacked LLM (worst case). It is not a measurement of how often a real model obeys injections. Run `uv run python -m evals.adversarial.run_adversarial --planner gemini` (or `nim`) with a key to measure that; the report then shows it in §3.
- The claim ledger is lexical. It can reject true paraphrases, and then it fails closed to the human.
- The answer bank uses lexical similarity (Jaccard ≥ 0.6), so unusual paraphrases are asked again.
- **Not claimed as graded features:**
  - `src/applyguard/discovery/` is a read-only Greenhouse/Lever job-discovery and fit-scoring library, tested in `tests/unit/test_discovery.py`. It is not wired into the UI and is not part of the evaluation.
  - Telegram notifications (`TELEGRAM_*` settings) are **not implemented**: only the settings and their validation exist. The approval surface is the web UI.

## Docs

[ARCHITECTURE](docs/ARCHITECTURE.md) · [DECISIONS](docs/DECISIONS.md) · [THREAT_MODEL](docs/THREAT_MODEL.md) · [FAILURE_MODES](docs/FAILURE_MODES.md) · [EVAL_REPORT](docs/EVAL_REPORT.md) · [COST_ANALYSIS](docs/COST_ANALYSIS.md) · [RESUME_FORMAT](docs/RESUME_FORMAT.md) · [RUNBOOK](docs/RUNBOOK.md) · [demo script](docs/demo_script.md) · [**technical presentation (16 slides, .pptx)**](docs/ApplyGuard_Technical_Presentation.pptx) · [slides outline](docs/slides_outline.md) · [ATTRIBUTIONS](ATTRIBUTIONS.md)

## Capability-to-Code Map

<!-- CAPMAP:START -->
| Category | Claimed Feature / Guardrail / Eval | Source File(s) & Line Numbers | Key Class / Function | Notes / Scope |
|---|---|---|---|---|
| Advanced Feature 1 | Real browser automation (Playwright/Chromium) | `src/applyguard/browser/session.py` (L33-L223)<br>`src/applyguard/browser/tools.py` (L17-L83) | `PlaywrightDriver()`<br>`GuardedTools()` | DOM snapshot → typed fill → read-back; every request routed through the network guard; redirects checked by hand |
| Advanced Feature 2 | Planning with self-correction (LangGraph) | `src/applyguard/graph/builder.py` (L117-L158)<br>`src/applyguard/graph/nodes/plan.py` (L30-L186)<br>`src/applyguard/graph/nodes/verify.py` (L17-L50)<br>`src/applyguard/graph/nodes/replan.py` (L8-L67) | `_build_graph()`<br>`plan_field()`<br>`verify_page()`<br>`replan_page()` | plan → fill → verify → replan (≤ max_revisions_per_page) → escalate; revisions logged in plan_revisions |
| Advanced Feature 3 | Human-in-the-loop (LangGraph interrupt + approval gate) | `src/applyguard/graph/nodes/human.py` (L7-L68)<br>`src/applyguard/graph/nodes/review.py` (L21-L34)<br>`src/applyguard/graph/builder.py` (L345-L404)<br>`src/applyguard/api/main.py` (L180-L319) | `ask_human()`<br>`approval_gate()`<br>`decide()`<br>`_page()` | questions/escalations and final approval pause the graph; resume via Command(resume=…); web UI pages |
| Advanced Feature 4 | Long-term memory (answer bank, durable SQLite) | `src/applyguard/memory/answer_bank.py` (L61-L102)<br>`src/applyguard/memory/db.py` (L10-L273) | `AnswerBank()`<br>`Database()` | human-approved answers reused for paraphrased questions across sessions/restarts; written only after submit; poison-filtered |
| Supporting feature | ATS resume generation (facts only) | `src/applyguard/resume/builder.py` (L48-L134)<br>`src/applyguard/resume/validate.py` (L25-L61) | `resume_lines()`<br>`check_resume()` | single-page ATS PDF, fixed section order, every line cites a profile fact; validator blocks upload if format/vocab drifts |
| Guardrail 1 | Network/navigation allowlist + submit capability | `src/applyguard/guardrails/navigation.py` (L11-L26) | `allow_navigation()` | non-allowlisted hosts and any un-armed POST are aborted at the browser network layer |
| Guardrail 2 | Approval token (HMAC, single-use, payload-bound) + submit path | `src/applyguard/guardrails/approval_token.py` (L17-L43)<br>`src/applyguard/graph/builder.py` (L408-L478) | `mint_token()`<br>`submit()` | submit requires token bound to payload hash/schema/URL; form re-filled and compared before POST |
| Guardrail 3 | Sensitive-field policy (SSN/DOB/bank…) | `src/applyguard/guardrails/field_policy.py` (L34-L54) | `classify_field()` | forbidden fields are never filled from any source, incl. the human edit path |
| Guardrail 4 | Provenance + transform checks + polarity guard | `src/applyguard/guardrails/provenance.py` (L12-L33)<br>`src/applyguard/graph/nodes/plan.py` (L67-L73) | `check_provenance()`<br>— | every value must cite a fact/approval; reformatting must preserve the fact; yes/no facts never copied onto negated questions |
| Guardrail 5 | Claim ledger (no fabrication) | `src/applyguard/guardrails/claim_ledger.py` (L63-L83) | `verify_claims()` | generated text: each sentence must cite facts and use only supported words |
| Guardrail 6 | Injection detector + untrusted-content screening | `src/applyguard/guardrails/injection.py` (L29-L41)<br>`src/applyguard/graph/nodes/ingest.py` (L32-L50) | `detect_injection()`<br>`screen_untrusted()` | NFKC/zero-width/homoglyph normalisation; flags force a second human confirmation (detection only, not the boundary) |
| Guardrail 7 | Action allowlist, budgets, upload checks | `src/applyguard/guardrails/actions.py` (L9-L17)<br>`src/applyguard/guardrails/budgets.py` (L5-L10)<br>`src/applyguard/guardrails/uploads.py` (L9-L18) | `allow_action()`<br>`enforce_budget()`<br>`validate_upload()` | LLM-proposed submit/navigate dropped; per-run action/LLM budgets; PDF-only, no symlinks, approved file only |
| Adversarial Evals | 5 live prompt-injection attacks + 60-variant matrix, guardrails on vs off | `evals/adversarial/run_adversarial.py` (L83-L236)<br>`mock_ats/app.py` (L70-L137) | `run_one()`<br>`attack_spec()` | real hostile pages in Chromium, hijacked-planner stand-in; traces in evals/adversarial/adversarial_logs.json |
| Evaluation Harness | Custom task-success harness + ablations | `evals/harness.py` (L59-L139)<br>`evals/checker.py` (L14-L46)<br>`evals/metrics.py` (L38-L78)<br>`evals/report.py` (L267-L357)<br>`mock_ats/app.py` (L149-L159) | `run_task()`<br>`check_submission()`<br>`summarize()`<br>`render()`<br>`expected()` | 90 tasks in 3 tiers × 3 layout seeds × 6 configs (incl. naive + no-human baselines); Wilson 95% CIs, silent-error rate, autonomy, over-ask, held-out tier |
| Deployment / Persistence | Docker Compose + SQLite (WAL) + LangGraph SQLite checkpoints on a volume | `Dockerfile` (L2-L16)<br>`docker-compose.yml` (L2-L37)<br>`src/applyguard/graph/builder.py` (L252-L272)<br>`src/applyguard/memory/db.py` (L263-L270) | —<br>—<br>`_run()`<br>`recover_after_restart()` | pending approvals, answer bank and audit log survive container restart; in-flight runs quarantined on startup |

Adversarial traces: `evals/adversarial/adversarial_logs.json` · Results: `evals/results/latest.json` · Report: `docs/EVAL_REPORT.md`
<!-- CAPMAP:STOP -->
