"""Provenance guardrail: every non-empty value must cite a known source, and transforms must preserve the source."""

import re
from collections.abc import Mapping

from applyguard.guardrails import GuardrailDecision

SOURCE_PREFIXES = ("approval:", "default:", "answer:", "human:")


# CAPMAP:BEGIN guardrail.provenance
def check_provenance(value: str | None, source_ids: list[str], facts: Mapping[str, str]) -> GuardrailDecision:
    if value in (None, ""):
        return GuardrailDecision(True, "provenance", "empty value")
    valid = bool(source_ids) and all(source.startswith(SOURCE_PREFIXES) or source in facts for source in source_ids)
    return GuardrailDecision(valid, "provenance", "sources verified" if valid else "unknown source")


def _nanp(value: str) -> str | None:
    """10-digit North American number, accepting only an optional leading country code 1. Anything else is not comparable."""
    digits = re.sub(r"\D", "", value)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits if len(digits) == 10 else None


def check_transform(original: str, transformed: str, kind: str) -> GuardrailDecision:
    """A replanned value may only re-format its cited fact; it may not introduce new information."""
    if kind == "phone":
        ok = _nanp(original) is not None and _nanp(original) == _nanp(transformed)
    elif kind == "option":
        ok = re.match(rf"\s*{re.escape(original.strip())}(?![\w])", transformed, re.I) is not None and bool(original.strip())
    elif kind == "case":
        ok = original.casefold() == transformed.casefold()
    elif kind == "split_name":
        ok = transformed in original.split()
    else:
        ok = original == transformed
    return GuardrailDecision(ok, "provenance", f"transform {kind} {'preserves' if ok else 'changes'} the cited fact")


# CAPMAP:END guardrail.provenance
