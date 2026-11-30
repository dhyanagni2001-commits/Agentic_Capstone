from applyguard.errors import GuardrailBlocked


# CAPMAP:BEGIN guardrail.budgets
def enforce_budget(current: int, maximum: int, kind: str) -> None:
    """Hard caps on actions, LLM calls and revisions per run; exceeding one stops the run."""
    if current >= maximum:
        raise GuardrailBlocked(f"budget: {kind} limit reached ({maximum})")


# CAPMAP:END guardrail.budgets
