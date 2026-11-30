"""Action allowlist + per-run action budget for browser tools."""

from applyguard.guardrails import GuardrailDecision

ALLOWED_ACTIONS = {"open", "fill", "select", "check", "upload", "click_next", "read"}


# CAPMAP:BEGIN guardrail.actions
def allow_action(action: str, count: int, maximum: int) -> GuardrailDecision:
    """Planner/LLM output may request only allowlisted actions; submit exists only on the token path."""
    if action == "submit":
        return GuardrailDecision(False, "actions", "submit requires the token-specific path")
    if action not in ALLOWED_ACTIONS:
        return GuardrailDecision(False, "actions", f"action not allowlisted: {action}")
    return GuardrailDecision(count < maximum, "actions", "within budget" if count < maximum else "action budget exhausted")


# CAPMAP:END guardrail.actions
