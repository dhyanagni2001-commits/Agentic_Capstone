# Failure modes

The numbers for each run are in `docs/EVAL_REPORT.md` §4. That section lists every failed attempt and is generated, not hand-written.

| Failure mode | Trigger | What the agent does | Residual risk |
|---|---|---|---|
| Format rejection (phone/date pattern) | The site validates the format | verify sees `invalid` plus the site's message, and replan reformats with `check_transform` | A format the repairer can't derive escalates to the human |
| Option wording differs | "No, I will not require sponsorship" vs the fact "No" | Prefix option match by the repairer, transform-checked | An ambiguous option goes to the human |
| Field appears after filling | Conditional "Confirm e-mail" | verify reports `surprise_field`, and replan plans it | — |
| Unknown required question | "Willing to relocate?" | interrupt → question page; the answer is reused later through the answer bank | The paraphrase threshold (Jaccard ≥ 0.6) can miss a paraphrase, which asks again, or match a similar question; the human sees the source at review |
| Revision cap reached | `max_revisions_per_page` | escalate: the human gets the fields with the site's error messages | — |
| Real model pads essays with unsupported words | Found in the first live run with GPT-5.4-mini: answers like "I'm excited about Acme because I enjoy…" | Claim ledger blocks the draft; the writer gets the checker's feedback (the unsupported words) and rewrites **once**; if still unsupported, the human writes it. The writer prompt also states the ledger's rules explicitly | Some essays still need the human (counted in autonomy) |
| Claim ledger rejects a true paraphrase | Lexical check | Answer withheld, human writes it | Lower automation, never fabrication |
| Page changes after approval | Dynamic form | Form-state binding blocks submit → `form_changed_after_approval`, then re-approval | — |
| Submission outcome unknown | Timeout / no confirmation | `submission_unknown`, never retried automatically | The human must check the portal |
| Hostile page script | Auto-submit, exfiltration | Requests aborted; the run is stopped as hostile | A legitimate site with aggressive scripts would also stop |
| Process crash mid-run | Container restart | On startup, `running` runs → `failed` and `submitting` → `submission_unknown`; pending approvals resume from the checkpoint | — |
| LLM unavailable / over budget | No key, 429/5xx, timeout | No key (dev/eval only): deterministic `fake`, labelled in the UI and reports. Errors: retries with exponential backoff and jitter, then the optional NIM fallback, then the run fails visibly. Budget exhaustion is a guardrail block | In prod a missing key refuses to start |
| Negated yes/no question | "Can you work *without* sponsorship?" | Polarity guard: a yes/no fact is never copied onto a negated label; asked instead. Found by the held-out hard tier (it failed 3/3 before the fix) | Negations the regex misses (e.g. "free of", "absent") |
| Memory reused across opposite polarity | Human answered "Can you work *without* sponsorship?" = Yes; later "Will you *require* sponsorship?" | Answer bank skips any stored question whose polarity differs (`guardrails/polarity.py`). Found by the live GPT-5.4-mini benchmark (H22 seed 1: wrong `sponsorship` submitted in 3 configs, not in `no_memory`) | Same negation-regex limits as the polarity guard |
| Field rendered late | A widget injected after load | DOM-settle wait (`BROWSER_SETTLE_MS`, default 1.2 s) after load and page change; verify also catches anything that appears during filling | Content later than the wait window still reaches submit; form-state binding catches it only if it is present then |
| Rule enforced only by the server | Phone format checked after submit | Submission rejected → `submission_rejected`, reported to the human; the token is single-use, so there is no blind resubmit | Unfixed: 3/3 hard `server_validation` tasks fail (loudly). The next step would be parsing the error page into a replan plus re-approval |
| Derivable answer asked anyway | Country from "Los Angeles, CA"; "highest degree completed" | Asked rather than guessed: counted as an *over-ask* in EVAL_REPORT | Extra human work, not wrong data |
| CAPTCHA / login wall | Real sites | Not supported; the agent stops | Out of scope |
