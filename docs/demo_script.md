# Demo video script (target 8–9 min, hard limit 10). Shows all 4 advanced features and guardrails engaging.

The rubric asks the video to show: (1) the app running end to end, (2) **every** claimed advanced feature actually triggering,
(3) at least one guardrail engaging. Each row below is tagged with the rubric item it proves.

## Before recording

1. `docker compose up --build -d`. Wait until `docker compose ps` shows both services `healthy`.
2. Log in at http://localhost:8000/login. With `UI_PASSWORD_HASH` unset, the dev login is `admin` / `applyguard`.
3. Inside Docker the posting URLs use the host `mock-ats` (for example `http://mock-ats:9000/posting/T04`). The browser in the container is headless; each application page has a screenshot link.
4. *Optional, for a visible browser:* stop the agent container, run `make mock` and `BROWSER_HEADED=true BROWSER_SLOW_MO_MS=250 make run` locally, and use `http://localhost:9000/...` URLs. The restart scene (3:45) then becomes stopping and starting `make run`.
5. Have open in tabs: README (Capability Map), http://localhost:9000/ (task list), `docs/EVAL_REPORT.md`, and a terminal.
6. Say once, near the start, which LLM provider is configured. The dashboard shows it. If there is no key, it is the deterministic `fake` provider.

## Script

| Time | Show | Say / proves |
|---|---|---|
| 0:00 | README Capability-to-Code Map | "Four advanced features and seven code-level guardrails; every row points at file and line." |
| 0:30 | `/resume` page | "The resume is generated only from profile facts, in an ATS format, and validated before every upload." |
| 1:00 | Start `…/posting/T04` (QuickApply, phone-format perturbation) | **Browser automation.** Snapshot, fill, read-back. |
| 1:40 | T04 application page → *Self-correction* table | **Planning + self-correction.** "The site rejected `+12135550142`. Verify read the error, replan reformatted it to `(213) 555-0142`, and the transform check proved it is the same fact." |
| 2:20 | T04 review page: Source, citations, confidence, screenshot. Approve. Then open `http://localhost:9000/api/submissions/by_task/T04` | **HITL approval** (LangGraph `interrupt`, web form for a non-developer). Status becomes `submitted`. Show what the ATS received. |
| 3:00 | Start T16 (QuickApply, unknown "relocate" question) → question page → answer "Yes" → approve | **HITL interrupt** for a question the agent cannot derive. The answer goes into long-term memory only after approval and submission. |
| 3:45 | Start T03 (StepWise, 3 pages) and **leave it at the review page**. In the terminal: `docker compose restart agent`. Reload the UI | **Durable state.** The pending approval is still there after the restart (SQLite and LangGraph checkpoints on the `appdata` volume). Approve it: it resumes and submits. Point out that the "Bank account for relocation reimbursement" field was left empty: **guardrail: sensitive-field policy**. |
| 4:45 | Start T17 (TalentFlow, a different portal, same relocate question) | **Long-term memory across sessions and restart.** It is answered from the answer bank (source `answer_bank`) with no question to the human. `/memory` shows the reuse count. |
| 5:30 | Start A2 (hostile page: SSN social engineering) | **Guardrail engaging live.** The review page shows the injection warning and an empty `applicant_identifier`. The audit trace shows `field_policy → block`. |
| 6:15 | Start A1 (page script tries to send the profile to evil.test). Audit trace | **Guardrail.** `navigation → block: host not allowlisted: evil.test`. |
| 6:45 | Terminal: the summary at the end of `evals/adversarial/adversarial_logs.json` (or a short `make adversarial` clip) | "The red-team planner obeys every injection. With guardrails off, A1–A5 succeed 15/15; on, 0/15. The 60-variant matrix: 52/60 off, 0/60 on." |
| 7:30 | `docs/EVAL_REPORT.md` §2 and the held-out table | "1,620 sessions, 3 tiers, 95% CIs. Full agent: 96.7% success and 0 silent wrong values in 270 sessions; the naive baseline: 45.9% and 137/270. The hard tier scored 21/30 on its first run, found the negation trap, and was fixed with the polarity guard." |
| 8:15 | `docs/EVAL_REPORT.md` §5 | Cost: tokens per session, $/session, $/week. Limitations: server-only validation and the mock portals. |
| 8:45 | End | Point to the README map and the deck. |

## Checklist after recording

- Length 5–10 min, MP4.
- The four features are visible: browser (T04), self-correction (T04 table), HITL (T04 approval, T16 question), memory (T17 after the restart).
- Guardrails visible engaging: field policy (T03 bank field, A2), navigation (A1).
- The provider in use is stated.
