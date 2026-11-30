import hashlib
import hmac
import secrets
from dataclasses import dataclass

from fastapi import HTTPException, Request, Response
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from applyguard.config import Settings

COOKIE = "applyguard_session"
SESSION_MAX_AGE = 8 * 60 * 60


@dataclass(frozen=True)
class Session:
    username: str
    csrf: str


def _serializer(settings: Settings) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(settings.session_secret.get_secret_value(), salt="applyguard-session-v1")


def verify_password(password: str, encoded: str) -> bool:
    """Verify the versioned PBKDF2 password encoding in constant time."""
    try:
        algorithm, rounds, salt, expected = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256" or not 100_000 <= int(rounds) <= 2_000_000:
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(rounds)).hex()
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def authenticate(username: str, password: str, settings: Settings) -> bool:
    username_ok = hmac.compare_digest(username, settings.ui_username)
    password_ok = verify_password(password, settings.ui_password_hash.get_secret_value())
    return username_ok and password_ok


def new_session(settings: Settings) -> tuple[str, Session]:
    session = Session(settings.ui_username, secrets.token_urlsafe(32))
    return _serializer(settings).dumps({"u": session.username, "c": session.csrf}), session


def read_session(request: Request, settings: Settings) -> Session:
    token = request.cookies.get(COOKIE, "")
    try:
        data = _serializer(settings).loads(token, max_age=SESSION_MAX_AGE)
        if set(data) != {"u", "c"} or data["u"] != settings.ui_username:
            raise BadSignature("invalid claims")
        return Session(data["u"], data["c"])
    except (BadSignature, SignatureExpired, TypeError, KeyError) as exc:
        raise HTTPException(401, "authentication required") from exc


def require_csrf(request: Request, session: Session, form_token: str | None = None) -> None:
    supplied = form_token or request.headers.get("X-CSRF-Token", "")
    if not supplied or not hmac.compare_digest(supplied, session.csrf):
        raise HTTPException(403, "invalid CSRF token")


def set_session_cookie(response: Response, token: str, secure: bool) -> None:
    response.set_cookie(
        COOKIE,
        token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        secure=secure,
        samesite="strict",
        path="/",
    )
