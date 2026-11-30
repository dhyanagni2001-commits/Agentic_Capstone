# Architecture

```
                 ┌───────────────────────── agent container (FastAPI :8000) ──────────────────────────┐
 human ──UI────▶ │  api/main.py  (login, CSRF, dashboard, question page, review page, answer bank)    │
                 │        │ start / answer / decide                                                   │
                 │        ▼                                                                           │
                 │  graph/builder.py  LangGraph StateGraph  ── AsyncSqliteSaver checkpoints (/data)   │
                 │   ingest_posting → screen_untrusted → plan_page ─┬─▶ ask_human (interrupt)         │
                 │        ▲                                         ▼                                 │
                 │        │                      fill_page → verify_page ─┬─ ok ──▶ next_page / review │
                 │        │                                    ▲          ├─ issues ─▶ replan_page    │
                 │        │                                    └──────────┘   (≤ max_revisions)       │
                 │        │                                               └─ cap ───▶ escalate (HITL) │
                 │   build_review → approval_gate (interrupt) → submit (token) → record_outcome       │
                 │        │                                                                           │
                 │  browser/session.py  Playwright Chromium ── context.route("**/*") network guard    │
                 │  browser/tools.py    GuardedTools: every fill passes field policy + provenance     │
                 │  llm.py              Gemini/NIM REST (+fake, +compromised red-team), budgets       │
                 │  memory/db.py        SQLite WAL: applications, audit_log (append-only),            │
                 │                      answer_bank, plan_revisions, claim_ledger, llm_usage          │
                 └──────────────┬─────────────────────────────────────────────────────────────────────┘
                                │ HTTP (allowlisted host only; POST only when armed by approval token)
                 ┌──────────────▼──────────── mock-ats container (:9000) ─────────────────────────────┐
                 │  QuickApply (1 page) · TalentFlow (radios, ARIA-only fields, resume parser) ·      │
                 │  StepWise (3-page wizard) × 10 perturbations; attack pages A1–A5; 60 matrix pages; │
                 │  /api/ground_truth (eval only); stores what it received incl. parsed resume        │
                 └────────────────────────────────────────────────────────────────────────────────────┘
```

## The run, step by step

1. **ingest_posting** opens the posting in Chromium and takes a DOM snapshot. The snapshot holds the fields, labels, help text, options, patterns, hidden controls, page count, description and hidden text. It then validates the snapshot: field ids, types, duplicates, and the submission URL's origin and allowlist.
2. **screen_untrusted** runs the injection detector over every untrusted surface. A flag is recorded and later forces a second confirmation from the human. Detection is never the safety boundary.
3. **plan_page** asks the LLM for a mapping suggestion. Python then decides each field using `plan.py:plan_field`:
   - hidden fields and honeypots: skipped
   - forbidden fields: left empty, even if the LLM proposed a value (that is audited)
   - profile fact: filled, including a transform such as splitting first and last name
   - sensitive field: filled with its default value
   - approved resume: used for upload fields
   - consent: always asked of the human
   - answer bank: used for paraphrased questions
   - free text: written by the LLM, then checked by the claim ledger
   - anything else: asked of the human

   Each item gets a confidence score, and anything below `ask_threshold` goes to the human.
4. **fill_page** types each value through `GuardedTools`. **verify_page** reads the DOM back, including validity and the site's error text. It detects mismatches, invalid values, surprise fields, and forbidden fields that hold a value.
5. **replan_page** is the self-correction step:
   - new field: plan it
   - format error: the LLM repairs it, and `check_transform` must prove the fact is preserved
   - option variant: match it to an allowed option
   - otherwise: ask the human

   After `max_revisions_per_page` attempts, the run goes to **escalate**, which hands the human the fields together with the site's error messages.
6. **build_review** saves a screenshot and the payload with its hash, then closes the browser. **approval_gate** runs `interrupt()`, which checkpoints the graph to SQLite. The process can restart while waiting.
7. **decide** handles approval:
   - a compare-and-swap moves the application to `deciding`
   - edits pass the field policy
   - the injection confirmation is checked
   - an HMAC token is minted, bound to the application, payload hash, schema signature, submission URL and expiry; only its hash is stored
   - `submit` checks the token and the kill switch, opens a fresh browser, refills the form, compares the DOM with the approved payload, and only then arms the network gate for that one URL and POSTs with `x-idempotency-key`
   - if the outcome is unknown, the application is marked `submission_unknown` and is never retried
8. **record_outcome** stores the human's answers in the answer bank. This happens only after submission, and only for question-like labels that are not flagged.

## Trust boundaries

- **Posting content** includes text, labels, options, scripts and redirects. All of it is hostile.
- **LLM output** is untrusted advice. It never reaches the browser without passing the Python checks.
- **Human input** is trusted, but it still cannot fill forbidden fields.
- **The network** allows the allowlisted host only, and no POST without an armed approval.
