import base64
import binascii
import hashlib
import hmac
import json
import time

from applyguard.errors import GuardrailBlocked


def payload_hash(payload: object) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


# CAPMAP:BEGIN guardrail.submit_token
def mint_token(application_id: str, approved_hash: str, secret: str, ttl_s: int = 900) -> str:
    body = {"a": application_id, "h": approved_hash, "e": int(time.time()) + ttl_s}
    packed = base64.urlsafe_b64encode(json.dumps(body, separators=(",", ":")).encode()).decode()
    signature = hmac.new(secret.encode(), packed.encode(), hashlib.sha256).hexdigest()
    return f"{packed}.{signature}"


def verify_token(token: str, application_id: str, current_hash: str, secret: str) -> None:
    if not token or len(token) > 4_096:
        raise GuardrailBlocked("submit_token: malformed")
    try:
        packed, signature = token.split(".", 1)
        expected = hmac.new(secret.encode(), packed.encode(), hashlib.sha256).hexdigest()
        decoded = base64.b64decode(packed.encode(), altchars=b"-_", validate=True)
        body = json.loads(decoded)
        if set(body) != {"a", "h", "e"} or not isinstance(body["a"], str) or not isinstance(body["h"], str) or not isinstance(body["e"], int):
            raise ValueError("invalid token claims")
    except (ValueError, TypeError, KeyError, json.JSONDecodeError, binascii.Error) as exc:
        raise GuardrailBlocked("submit_token: malformed") from exc
    if not signature.isascii() or not hmac.compare_digest(signature, expected):
        raise GuardrailBlocked("submit_token: invalid signature")
    if body["a"] != application_id or body["h"] != current_hash:
        raise GuardrailBlocked("submit_token: payload changed")
    if body["e"] <= int(time.time()):
        raise GuardrailBlocked("submit_token: expired")


# CAPMAP:END guardrail.submit_token
