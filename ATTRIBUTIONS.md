# Attributions

No external source code was copied or substantially adapted into this repository. If that changes, each adapted block must carry
`# Adapted from <source URL> — <one-line rationale>` and be listed here.

Libraries used through their public APIs: FastAPI, Starlette, Pydantic / pydantic-settings, LangGraph and
langgraph-checkpoint-sqlite, Playwright for Python, httpx, PyYAML, structlog, aiosqlite, uvicorn, pytest, ruff.

Reference documentation consulted (API usage, no code copied): Playwright `BrowserContext.route` / `Route.fetch` / `Route.fulfill`;
LangGraph `interrupt()` / `Command(resume=…)` / `AsyncSqliteSaver`; Gemini `generateContent` REST API; PDF 1.4 reference (text objects, `Tj`).

The mock ATS portals (QuickApply, TalentFlow, StepWise) are original and imitate generic ATS interaction patterns. They do not reproduce any vendor's markup, branding or code.
