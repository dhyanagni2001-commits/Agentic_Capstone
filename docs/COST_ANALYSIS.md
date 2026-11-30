# Cost analysis

All measured numbers are in **`docs/EVAL_REPORT.md` §5**, generated from the run's token accounting (`llm_usage` table) and `configs/prices.yaml`.

Method:
- **Tokens per session:** the sum of `tokens_in` / `tokens_out` over all LLM calls of an application. These are real counts when Gemini or NIM is used, and chars/4 estimates (flagged `estimated`) for the deterministic provider.
- **$ per session:** tokens × list price per 1M tokens, per model. This is a projection, not an invoice. Re-check prices before you quote them.
- **Deployment per week:**
  - Local Docker: incremental power × electricity price × 168 h.
  - Optional VM: hourly on-demand price × 168 h.
  - There is no managed database; SQLite on a volume costs nothing extra.

Cost controls in code:
- `MAX_LLM_CALLS_PER_RUN` (a guardrail block when exceeded)
- `MAX_ACTIONS_PER_RUN`
- bounded `MAX_REVISIONS_PER_PAGE`
- facts-only planning, so most fields need no LLM call
- answer-bank reuse, which removes repeat human and LLM work
