from collections.abc import Callable
from dataclasses import dataclass

from applyguard.errors import GuardrailBlocked


@dataclass(frozen=True)
class GuardrailDecision:
    allowed: bool
    guardrail: str
    reason: str


def guard[T](decision: GuardrailDecision, action: Callable[[], T]) -> T:
    """Execute an action only after an enforceable policy decision."""
    if not decision.allowed:
        raise GuardrailBlocked(f"{decision.guardrail}: {decision.reason}")
    return action()
