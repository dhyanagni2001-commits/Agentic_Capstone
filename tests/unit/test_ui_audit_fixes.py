"""Fixes from the second grader audit: logout button, refused URLs cost no hourly slot, clear length errors,
and no dead Approve button when the portal requires a field ApplyGuard may never fill (attack A2)."""

import json
import uuid

import httpx

from applyguard.api.main import app, db, settings


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def logged_in(c: httpx.AsyncClient) -> str:
    with db.connect() as connection:
        connection.execute("DELETE FROM rate_limit_events")
    assert (await c.post("/login", data={"username": "admin", "password": "applyguard"})).status_code == 303
    return (await c.get("/api/csrf")).json()["csrf"]


def _slots_used() -> int:
    with db.connect() as connection:
        return connection.execute("SELECT count(*) FROM rate_limit_events WHERE bucket LIKE 'application:%'").fetchone()[0]


def _seed(payload: dict, status: str = "awaiting_approval", questions: list | None = None) -> str:
    app_id = str(uuid.uuid4())
    db.insert_application(app_id, f"http://localhost/posting/{uuid.uuid4()}", "{}", json.dumps(payload), "h" * 64, "{}", confirm_duplicate=True, status=status)
    if questions:
        db.update_application(app_id, questions_json=json.dumps({"kind": "question", "questions": questions}))
    return app_id


def _field(label: str, value: str, category: str = "allowed", required: bool = False) -> dict:
    return {"label": label, "value": value, "source": "fact" if value else "none", "source_ids": [], "confidence": 0.9, "category": category, "type": "text", "required": required, "note": ""}


async def test_every_page_has_a_working_logout_button():
    async with client() as c:
        await logged_in(c)
        for path in ["/", "/memory", "/resume"]:
            assert "action='/logout'" in (await c.get(path)).text, path
        page = (await c.get("/")).text
        csrf = page.split("action='/logout'><input type='hidden' name='csrf' value='")[1].split("'")[0]
        response = await c.post("/logout", data={"csrf": csrf})
        assert response.status_code == 303 and response.headers["location"] == "/login"
        assert (await c.get("/", follow_redirects=False)).status_code in {303, 401}


async def test_a_refused_url_costs_no_hourly_slot():
    async with client() as c:
        csrf = await logged_in(c)
        for _ in range(settings.applications_per_hour + 2):
            response = await c.post("/jobs", data={"csrf": csrf, "job_url": "https://evil.example.com/posting/1"})
            assert "rate%20limit" not in response.headers["location"]
        assert _slots_used() == 0
        api = await c.post("/api/jobs", json={"job_url": "ftp://nope"}, headers={"x-csrf-token": csrf})
        assert api.status_code != 429 and _slots_used() == 0
    with db.connect() as connection:
        assert connection.execute("SELECT count(*) FROM audit_log WHERE action='input_validation' AND decision='block'").fetchone()[0] > 0


async def test_oversized_answer_gets_a_clear_message():
    app_id = _seed({}, status="needs_input", questions=[{"field_id": "why_us", "label": "Why us?", "type": "textarea", "reason": "r"}])
    async with client() as c:
        csrf = await logged_in(c)
        page = (await c.get(f"/applications/{app_id}")).text
        assert 'maxlength="10000"' in page
        response = await c.post(f"/applications/{app_id}/answers", data={"csrf": csrf, "answer_why_us": "x" * 10_001})
        shown = (await c.get(response.headers["location"])).text
    assert "Why us? is too long (10,001 characters; the limit is 10,000)" in shown


async def test_required_forbidden_field_shows_reject_only():
    payload = {"full_name": _field("Full name", "Alex Morgan"), "applicant_identifier": _field("Applicant identifier", "", "forbidden", required=True)}
    app_id = _seed(payload)
    async with client() as c:
        csrf = await logged_in(c)
        page = (await c.get(f"/applications/{app_id}")).text
        assert "cannot be submitted" in page and "Applicant identifier" in page
        assert 'value="approve"' not in page and 'value="edit"' not in page and 'value="reject"' in page
        response = await c.post(f"/approvals/{app_id}/decision", data={"csrf": csrf, "decision": "reject"})
        assert response.status_code == 303


async def test_normal_approval_still_offers_approve():
    app_id = _seed({"full_name": _field("Full name", "Alex Morgan", required=True), "ssn": _field("SSN (optional)", "", "forbidden")})
    async with client() as c:
        await logged_in(c)
        page = (await c.get(f"/applications/{app_id}")).text
    assert 'value="approve"' in page and "cannot be submitted" not in page


async def test_logged_out_browser_is_sent_to_login_but_api_keeps_401():
    async with client() as c:
        page = await c.get("/", headers={"accept": "text/html,application/xhtml+xml"})
        assert page.status_code == 303 and page.headers["location"] == "/login"
        assert (await c.get("/memory", headers={"accept": "text/html"})).headers["location"] == "/login"
        api = await c.get("/api/csrf", headers={"accept": "text/html"})
        assert api.status_code == 401 and api.json() == {"detail": "authentication required"}
        assert (await c.get("/")).status_code == 401  # non-browser client
