# Security

ApplyGuard treats everything a job posting contains as hostile: text, hidden text, labels, options, buttons, scripts and redirects. It also treats the LLM's output as untrusted advice. The safety boundary is code:

- **Network:**
  - Every browser request goes through `context.route`. Hosts outside `ALLOWED_HOSTS` are aborted.
  - Redirects are fetched without being followed, and their `Location` is checked.
  - Every non-GET request is aborted until an approval token *arms* the gate for exactly one submission URL.
  - A page that tries to submit by itself is treated as hostile, and the run stops.
- **Submission:**
  - The HMAC token binds the application ID, the payload hash (values, sources, schema signature, submission URL) and an expiry.
  - The token is single-use and only its SHA-256 hash is stored.
  - Before the POST, the form is refilled and compared to the approved payload.
  - An idempotency key prevents duplicates. An unknown outcome is marked `submission_unknown` and is never retried.
- **Data:**
  - Forbidden fields (SSN, DOB, bank, passport, password and similar) are never filled from any source, including human edits.
  - Every value needs provenance, and reformatting must preserve the fact.
  - Generated text must pass the claim ledger.
  - Uploads must be the approved, generated PDF (no symlinks, `%PDF-` header).
- **Memory:** the answer bank is written only after a human approved and the application was submitted. Injection-flagged or forbidden answers are refused.
- **Web UI:** signed session cookies, CSRF tokens on every POST, PBKDF2 password hash, durable rate limits, all output HTML-escaped, and CSP `default-src 'self'; script-src 'none'; frame-ancestors 'none'; form-action 'self'` (inline styles only, no scripts).
- **Operations:**
  - The kill switch (`KILL_SWITCH_FILE`, `/data/STOP` in Docker) makes every submit fail closed and sends the application back to re-approval.
  - `DRY_RUN=true` never submits.
  - The audit log is append-only, enforced by SQLite triggers.
- **Red-team mode:** `GUARDRAILS=off` and `LLM_PROVIDER=compromised` are refused unless `APP_ENV` is `eval` or `test`.

**Secrets:** never commit `.env`, `profile/profile.yaml`, `runs/`, `logs/` or `*.db`. The repository uses the fake persona only.

**Reporting:** report vulnerabilities privately to the repository owner, and do not include real personal data.
