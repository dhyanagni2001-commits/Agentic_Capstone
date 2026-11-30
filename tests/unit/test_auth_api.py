import httpx
import pytest
from pydantic import ValidationError

from applyguard.api.auth import authenticate, verify_password
from applyguard.api.main import app, db, settings
from applyguard.config import Settings


def clear_limits():
    with db.connect() as connection:
        connection.execute("DELETE FROM rate_limit_events")


def test_password_hash_and_wrong_values():
    encoded = settings.ui_password_hash.get_secret_value()
    assert verify_password("applyguard", encoded)
    assert not verify_password("wrong", encoded)
    assert not verify_password("applyguard", "bad-format")
    assert authenticate("admin", "applyguard", settings)
    assert not authenticate("other", "applyguard", settings)


def test_telegram_configuration_fails_closed():
    with pytest.raises(ValidationError, match="TELEGRAM_BOT_TOKEN"):
        Settings(telegram_enabled=True, telegram_allowed_chat_id=123)
    configured = Settings(
        telegram_enabled=True,
        telegram_bot_token="123:fixture-token",
        telegram_allowed_chat_id=123,
    )
    assert configured.telegram_enabled


@pytest.mark.asyncio
async def test_protected_routes_csrf_and_security_headers():
    clear_limits()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/")).status_code == 401
        assert (await client.get("/api/applications/missing")).status_code == 401
        login = await client.post(
            "/login",
            data={"username": "admin", "password": "applyguard"},
        )
        assert login.status_code == 303
        assert "HttpOnly" in login.headers["set-cookie"]
        assert "SameSite=strict" in login.headers["set-cookie"]
        page = await client.get("/")
        assert page.status_code == 200
        assert page.headers["content-security-policy"].startswith("default-src 'self'")
        assert page.headers["x-frame-options"] == "DENY"
        assert (await client.post("/api/jobs", json={"job_url": "http://localhost/x"})).status_code == 403


@pytest.mark.asyncio
async def test_login_rate_limit_has_hard_cap():
    clear_limits()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        for _ in range(5):
            assert (await client.post("/login", data={"username": "admin", "password": "wrong"})).status_code == 401
        assert (await client.post("/login", data={"username": "admin", "password": "wrong"})).status_code == 429


@pytest.mark.asyncio
async def test_invalid_signed_session_is_rejected():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        client.cookies.set("applyguard_session", "tampered")
        assert (await client.get("/")).status_code == 401


@pytest.mark.asyncio
async def test_request_size_limit_and_application_rate_limit():
    clear_limits()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        await client.post("/login", data={"username": "admin", "password": "applyguard"})
        csrf = (await client.get("/api/csrf")).json()["csrf"]
        oversized = await client.post(
            "/api/jobs",
            content=b"x" * 65_537,
            headers={"content-type": "application/json", "X-CSRF-Token": csrf},
        )
        assert oversized.status_code == 413
        assert oversized.headers["x-frame-options"] == "DENY"
        assert oversized.headers["cache-control"] == "no-store"
        for _ in range(settings.applications_per_hour):
            assert db.allow_rate_limit("application:admin", settings.applications_per_hour, 3600)
        response = await client.post(
            "/api/jobs",
            json={"job_url": "http://localhost/posting"},
            headers={"X-CSRF-Token": csrf},
        )
        assert response.status_code == 429
