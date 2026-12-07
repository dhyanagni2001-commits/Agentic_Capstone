# Attributions

No external source code was copied or substantially adapted into this repository. If that changes, each adapted block must carry
`# Adapted from <source URL> — <one-line rationale>` and be listed here.

Libraries used through their public APIs: FastAPI, Starlette, Pydantic / pydantic-settings, LangGraph and
langgraph-checkpoint-sqlite, Playwright for Python, httpx, PyYAML, structlog, aiosqlite, uvicorn, pytest, ruff.

Reference documentation consulted (API usage, no code copied): Playwright `BrowserContext.route` / `Route.fetch` / `Route.fulfill`;
LangGraph `interrupt()` / `Command(resume=…)` / `AsyncSqliteSaver`; Gemini `generateContent` REST API; PDF 1.4 reference (text objects, `Tj`).

The mock ATS portals (QuickApply, TalentFlow, StepWise) are original and imitate generic ATS interaction patterns. They do not reproduce any vendor's markup, branding or code.

Ideas, no code: while adding real Greenhouse dry runs (2026-12-06), the README and `submit/greenhouse.js` of
https://github.com/BHUVAN-RJ/job-autopilot-v2 (a friend's personal job-application autopilot, MIT) were read to cross-check
Greenhouse behaviour (closed postings, EEO sections, the security-code step at submit). ApplyGuard's implementation
(`browser/snapshot.py`, `browser/session.py`, `graph/nodes/`) was written independently and shares no code with it.
