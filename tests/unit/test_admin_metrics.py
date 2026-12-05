"""Pause/resume (kill switch) and the ApplyGuard counters on /metrics."""

import httpx
import pytest

from applyguard.api.main import app, db, settings, workflow
from applyguard.errors import GuardrailBlocked


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def logged_in(c: httpx.AsyncClient) -> str:
    with db.connect() as connection:
        connection.execute("DELETE FROM rate_limit_events")
    assert (await c.post("/login", data={"username": "admin", "password": "applyguard"})).status_code == 303
    return (await c.get("/api/csrf")).json()["csrf"]


@pytest.fixture(autouse=True)
def not_paused():
    settings.kill_switch_file.unlink(missing_ok=True)
    yield
    settings.kill_switch_file.unlink(missing_ok=True)


async def test_pause_refuses_new_applications_and_resume_allows_them():
    async with client() as c:
        csrf = await logged_in(c)
        assert (await c.post("/admin/pause", data={"csrf": csrf})).status_code == 303
        assert settings.kill_switch_file.exists()
        assert "Paused." in (await c.get("/")).text
        with pytest.raises(GuardrailBlocked, match="paused"):
            await workflow.start("http://localhost/posting/T01")
        r = await c.post("/jobs", data={"csrf": csrf, "job_url": "http://localhost/posting/T01"})
        assert r.status_code == 303 and "paused" in (await c.get(r.headers["location"])).text
        assert "applyguard_paused 1.0" in (await c.get("/metrics")).text

        assert (await c.post("/admin/resume", data={"csrf": csrf})).status_code == 303
        assert not settings.kill_switch_file.exists()
        assert "Pause agent" in (await c.get("/")).text
        assert "applyguard_paused 0.0" in (await c.get("/metrics")).text


async def test_pause_needs_login_and_csrf():
    async with client() as c:
        assert (await c.post("/admin/pause", data={"csrf": "x"})).status_code in {401, 303}
        await logged_in(c)
        assert (await c.post("/admin/pause", data={"csrf": "wrong"})).status_code == 403
        assert (await c.post("/api/admin/pause")).status_code == 403  # JSON API needs the CSRF header
        assert not settings.kill_switch_file.exists()


async def test_pause_and_resume_are_audited():
    async with client() as c:
        csrf = await logged_in(c)
        await c.post("/admin/pause", data={"csrf": csrf})
        await c.post("/admin/resume", data={"csrf": csrf})
    with db.connect() as connection:
        actions = [r[0] for r in connection.execute("SELECT action FROM audit_log WHERE actor='human' AND action IN ('pause','resume') ORDER BY id DESC LIMIT 2")]
    assert actions == ["resume", "pause"]


async def test_metrics_exposes_applyguard_counters():
    db.audit(None, "guardrail", "field_policy", "block", {"test": True})
    async with client() as c:
        text = (await c.get("/metrics")).text
    for name in [
        "applyguard_applications",
        'applyguard_guardrail_decisions_total{decision="block",guardrail="field_policy"}',
        "applyguard_answer_bank_entries",
        "applyguard_answer_bank_reuses_total",
        "applyguard_plan_revisions_total",
        "applyguard_human_questions_total",
        "applyguard_paused",
        "python_info",  # platform metrics kept (process_* exist only on Linux)
    ]:
        assert name in text, name
