"""Web UI / API attack surface: XSS from hostile postings, path tricks, auth and CSRF bypass attempts, bad input."""

import json
import uuid

import httpx
import pytest

from applyguard.api.main import app, db, settings

XSS = "<script>alert(1)</script><img src=x onerror=alert(2)>\"'><svg/onload=alert(3)>"


def clear_limits():
    with db.connect() as connection:
        connection.execute("DELETE FROM rate_limit_events")


def seed_hostile_application(status: str = "awaiting_approval") -> str:
    """An application whose every attacker-controlled string carries an XSS payload."""
    app_id = str(uuid.uuid4())
    payload = {
        f"f{XSS}": {
            "label": XSS,
            "value": XSS,
            "source": XSS,
            "source_ids": [XSS],
            "confidence": 0.9,
            "category": XSS,
            "type": "text",
            "required": True,
            "note": XSS,
        }
    }
    db.insert_application(
        app_id,
        f"http://localhost/posting/{uuid.uuid4()}",
        json.dumps({"title": XSS, "company": XSS, "description": XSS, "hidden_text": XSS}),
        json.dumps(payload),
        "h" * 64,
        json.dumps({"flagged": True, "surfaces": {"hidden_text": [XSS]}}),
        confirm_duplicate=True,
        status=status,
    )
    if status == "needs_input":
        db.update_application(
            app_id, questions_json=json.dumps({"kind": "question", "questions": [{"field_id": XSS, "label": XSS, "type": "select", "options": [XSS], "reason": XSS, "suggested": XSS}]})
        )
    db.audit(app_id, "agent", XSS, "allow", {"x": XSS})
    return app_id


async def logged_in(client: httpx.AsyncClient) -> str:
    clear_limits()
    assert (await client.post("/login", data={"username": "admin", "password": "applyguard"})).status_code == 303
    return (await client.get("/api/csrf")).json()["csrf"]


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.mark.parametrize("status", ["awaiting_approval", "needs_input", "submitted"])
async def test_hostile_strings_are_escaped_on_every_page(status):
    app_id = seed_hostile_application(status)
    async with client() as c:
        await logged_in(c)
        for path in (f"/applications/{app_id}", "/"):
            page = (await c.get(path)).text
            assert "<script>alert(1)</script>" not in page
            assert "onerror=alert" not in page.replace("onerror=alert(2)&gt;", "") or "<img src=x onerror" not in page
            assert "<svg/onload" not in page
        api = await c.get(f"/api/applications/{app_id}")
        assert api.headers["content-type"].startswith("application/json")  # JSON, never sniffed as HTML


async def test_csp_blocks_scripts_everywhere():
    async with client() as c:
        await logged_in(c)
        for path in ("/", "/memory", "/resume", "/login"):
            csp = (await c.get(path)).headers.get("content-security-policy", "")
            assert "script-src 'none'" in csp and "frame-ancestors 'none'" in csp and "form-action 'self'" in csp


@pytest.mark.parametrize(
    "app_id",
    ["../../etc/passwd", "..%2f..%2fetc%2fpasswd", "%2e%2e/%2e%2e/etc/passwd", "nonexistent", "' OR 1=1 --", "a" * 500],
)
async def test_unknown_or_path_like_ids_never_read_files(app_id):
    async with client() as c:
        await logged_in(c)
        for path in (f"/applications/{app_id}", f"/applications/{app_id}/screenshot.png", f"/api/applications/{app_id}"):
            r = await c.get(path)
            assert r.status_code in (404, 422), (path, r.status_code)
            assert "root:" not in r.text


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/"),
        ("GET", "/memory"),
        ("GET", "/resume"),
        ("GET", "/resume.pdf"),
        ("GET", "/api/csrf"),
        ("GET", "/api/applications/x"),
        ("POST", "/api/jobs"),
        ("POST", "/jobs"),
        ("POST", "/api/applications/x/answers"),
        ("POST", "/api/applications/x/decision"),
        ("POST", "/approvals/x/decision"),
        ("GET", "/applications/x/screenshot.png"),
    ],
)
async def test_every_private_route_requires_login(method, path):
    async with client() as c:
        r = await c.request(method, path, json={} if method == "POST" else None)
        assert r.status_code in (401, 403, 422), (path, r.status_code)
        assert r.status_code != 200


@pytest.mark.parametrize("bad", [None, "", "wrong", "x" * 200])
async def test_state_changing_api_requires_valid_csrf(bad):
    app_id = seed_hostile_application()
    async with client() as c:
        await logged_in(c)
        headers = {} if bad is None else {"X-CSRF-Token": bad}
        for path, body in [
            ("/api/jobs", {"job_url": "http://localhost:9000/posting/T01"}),
            (f"/api/applications/{app_id}/decision", {"decision": "approve"}),
            (f"/api/applications/{app_id}/answers", {"answers": {"a": "b"}}),
        ]:
            assert (await c.post(path, json=body, headers=headers)).status_code == 403, path
    assert db_status(app_id) == "awaiting_approval"  # nothing changed


def db_status(app_id: str) -> str:
    with db.connect() as conn:
        return conn.execute("SELECT status FROM applications WHERE application_id=?", (app_id,)).fetchone()[0]


async def test_csrf_token_from_another_session_is_rejected():
    app_id = seed_hostile_application()
    async with client() as a, client() as b:
        await logged_in(a)
        csrf_b = await logged_in(b)
        r = await a.post(f"/api/applications/{app_id}/decision", json={"decision": "reject"}, headers={"X-CSRF-Token": csrf_b})
        assert r.status_code == 403
    assert db_status(app_id) == "awaiting_approval"


@pytest.mark.parametrize(
    "job_url",
    ["javascript:alert(1)", "file:///etc/passwd", "http://evil.test/posting", "http://admin:pw@localhost/x", "http://localhost/\nx", "", "x" * 3000],
)
async def test_job_creation_rejects_bad_urls(job_url):
    async with client() as c:
        csrf = await logged_in(c)
        before = count_applications()
        r = await c.post("/api/jobs", json={"job_url": job_url}, headers={"X-CSRF-Token": csrf})
        assert r.status_code in (409, 422), (job_url, r.status_code)  # 409 = refused by the URL guardrail, 422 = schema
        if r.status_code == 409:
            assert any(w in r.text for w in ("control characters", "absolute HTTP(S)", "host denied", "credentials")), r.text
        assert count_applications() == before  # refused before anything is stored or opened in the browser


def count_applications() -> int:
    with db.connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0]


@pytest.mark.parametrize("body", ['{"job_url": ', "[]", '{"job_url": 5}', '{"job_url": null}', "\x00\x01"])
async def test_malformed_json_is_a_client_error(body):
    async with client() as c:
        csrf = await logged_in(c)
        r = await c.post("/api/jobs", content=body, headers={"content-type": "application/json", "X-CSRF-Token": csrf})
        assert 400 <= r.status_code < 500


@pytest.mark.parametrize("decision", ["", "APPROVE", "approve;reject", "delete", "x" * 100])
async def test_unknown_decisions_change_nothing(decision):
    app_id = seed_hostile_application()
    async with client() as c:
        csrf = await logged_in(c)
        r = await c.post(f"/api/applications/{app_id}/decision", json={"decision": decision}, headers={"X-CSRF-Token": csrf})
        assert 400 <= r.status_code < 500
    assert db_status(app_id) == "awaiting_approval"


async def test_logout_invalidates_the_cookie():
    async with client() as c:
        csrf = await logged_in(c)
        assert (await c.post("/logout", data={"csrf": csrf})).status_code == 303
        assert (await c.get("/")).status_code == 401


async def test_login_does_not_reveal_which_part_was_wrong():
    clear_limits()
    async with client() as c:
        a = await c.post("/login", data={"username": "admin", "password": "nope"})
        b = await c.post("/login", data={"username": "nobody", "password": "applyguard"})
        assert a.status_code == b.status_code == 401 and a.text == b.text


async def test_health_endpoints_leak_nothing_sensitive():
    async with client() as c:
        for path in ("/healthz", "/readyz", "/metrics"):
            text = (await c.get(path)).text
            assert settings.approval_hmac_secret.get_secret_value() not in text
            assert settings.session_secret.get_secret_value() not in text
            assert "alex.morgan@example.com" not in text


async def test_ui_job_form_errors_are_shown_on_the_dashboard():
    """A refused URL and the hourly rate limit come back as a message on the dashboard, not a bare error body."""
    async with client() as c:
        csrf = await logged_in(c)
        r = await c.post("/jobs", data={"job_url": "http://evil.test/x", "csrf": csrf})
        assert r.status_code == 303 and r.headers["location"].startswith("/?error=")
        page = await c.get(r.headers["location"])
        assert "role='alert'" in page.text and "host denied" in page.text
        for _ in range(settings.applications_per_hour):  # refused URLs cost no slot, so fill the limit directly
            assert db.allow_rate_limit("application:admin", settings.applications_per_hour, 3600)
        r = await c.post("/jobs", data={"job_url": "http://localhost/posting/T01", "csrf": csrf})
        assert r.status_code == 303 and "rate limit" in (await c.get(r.headers["location"])).text.lower()


async def test_wrong_password_rerenders_the_form():
    clear_limits()
    async with client() as c:
        r = await c.post("/login", data={"username": "admin", "password": "nope"})
        assert r.status_code == 401 and 'name="password"' in r.text and "Invalid username or password" in r.text
