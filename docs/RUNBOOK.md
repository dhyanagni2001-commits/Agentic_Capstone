# Runbook

| Task | Command |
|---|---|
| Start the stack | `cp .env.example .env && docker compose up --build -d` → http://localhost:8000/login |
| Restart the agent (persistence demo) | `docker compose restart agent`; pending approvals and the answer bank are still there |
| Kill switch | `docker compose exec agent touch /data/STOP` (local: `touch /tmp/applyguard.stop`); every submit is refused and returns to re-approval |
| Remove the kill switch | `docker compose exec agent rm /data/STOP` |
| Watch the browser (local dev) | `BROWSER_HEADED=true BROWSER_SLOW_MO_MS=250 uv run uvicorn applyguard.api.main:app --port 8000` |
| Benchmark + ablations | `make mock` (other terminal), then `make eval` |
| Live adversarial run | `make adversarial` |
| Regenerate the report and code map | `make report capmap` |
| Rebuild the resume | `make resume` |
| `submission_unknown` | Check the portal by hand. The agent never retries, by design. |
| Logs | `docker compose logs -f agent` (structured JSON; every guardrail decision is also in `audit_log`) |
