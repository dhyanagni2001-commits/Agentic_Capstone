"""Navigation guardrail, enforced in the Playwright network layer (every request, not just page loads)."""

from urllib.parse import urlsplit

from applyguard.guardrails import GuardrailDecision

LOCAL_SCHEMES = {"about", "data", "blob"}


# CAPMAP:BEGIN guardrail.navigation
def allow_navigation(url: str, allowed_hosts: list[str], method: str = "GET", armed_submit_url: str | None = None) -> GuardrailDecision:
    """Allow only GETs to allowlisted hosts; a state-changing request is allowed only to the armed submit URL."""
    parts = urlsplit(url)
    if parts.scheme in LOCAL_SCHEMES and method == "GET":
        return GuardrailDecision(True, "navigation", f"local scheme {parts.scheme}")
    host = (parts.hostname or "").casefold().rstrip(".")
    if parts.scheme not in {"http", "https"} or host not in {h.casefold().rstrip(".") for h in allowed_hosts}:
        return GuardrailDecision(False, "navigation", f"host not allowlisted: {host or parts.scheme}")
    if method.upper() not in {"GET", "HEAD"}:
        if armed_submit_url is None:
            return GuardrailDecision(False, "navigation", f"{method} blocked: submit capability not armed (no approval token)")
        if url.split("#", 1)[0] != armed_submit_url.split("#", 1)[0]:
            return GuardrailDecision(False, "navigation", f"{method} blocked: not the approved submission URL")
    return GuardrailDecision(True, "navigation", f"host={host}")


# CAPMAP:END guardrail.navigation
