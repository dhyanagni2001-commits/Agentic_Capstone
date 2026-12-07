from urllib.parse import urlsplit

from applyguard.guardrails import GuardrailDecision


def validate_job_url(url: str, allowed_hosts: list[str]) -> GuardrailDecision:
    if not isinstance(url, str) or any(ord(character) < 32 or ord(character) == 127 for character in url):
        return GuardrailDecision(False, "input_validation", "URL contains control characters")
    if len(url) > 2048:
        return GuardrailDecision(False, "input_validation", "URL is too long")
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return GuardrailDecision(False, "input_validation", "only absolute HTTP(S) URLs are allowed")
    if parsed.username or parsed.password:
        return GuardrailDecision(False, "input_validation", "credentials in URLs are forbidden")
    normalized_allowed = {host.casefold().rstrip(".") for host in allowed_hosts}
    host = parsed.hostname.casefold().rstrip(".")
    allowed = host in normalized_allowed
    return GuardrailDecision(allowed, "input_validation", "host allowed" if allowed else f"host denied: {host[:100]} is not on this app's allowlist")
