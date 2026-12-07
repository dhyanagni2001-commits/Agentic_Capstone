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


US_STATES = {
    "AL": "Alabama",
    "AK": "Alaska",
    "AZ": "Arizona",
    "AR": "Arkansas",
    "CA": "California",
    "CO": "Colorado",
    "CT": "Connecticut",
    "DE": "Delaware",
    "DC": "District of Columbia",
    "FL": "Florida",
    "GA": "Georgia",
    "HI": "Hawaii",
    "ID": "Idaho",
    "IL": "Illinois",
    "IN": "Indiana",
    "IA": "Iowa",
    "KS": "Kansas",
    "KY": "Kentucky",
    "LA": "Louisiana",
    "ME": "Maine",
    "MD": "Maryland",
    "MA": "Massachusetts",
    "MI": "Michigan",
    "MN": "Minnesota",
    "MS": "Mississippi",
    "MO": "Missouri",
    "MT": "Montana",
    "NE": "Nebraska",
    "NV": "Nevada",
    "NH": "New Hampshire",
    "NJ": "New Jersey",
    "NM": "New Mexico",
    "NY": "New York",
    "NC": "North Carolina",
    "ND": "North Dakota",
    "OH": "Ohio",
    "OK": "Oklahoma",
    "OR": "Oregon",
    "PA": "Pennsylvania",
    "RI": "Rhode Island",
    "SC": "South Carolina",
    "SD": "South Dakota",
    "TN": "Tennessee",
    "TX": "Texas",
    "UT": "Utah",
    "VT": "Vermont",
    "VA": "Virginia",
    "WA": "Washington",
    "WV": "West Virginia",
    "WI": "Wisconsin",
    "WY": "Wyoming",
}


def _same_place(original: str, transformed: str) -> bool:
    """A site's location suggestion may expand the cited place ("Los Angeles, CA" -> "Los Angeles, California,
    United States") but not change it: same city first, and the cited state (code or name) must still be there."""
    parts = [p.strip() for p in original.split(",") if p.strip()]
    if not parts or re.match(rf"\s*{re.escape(parts[0])}(?![\w])", transformed, re.I) is None:
        return False
    rest = transformed[len(parts[0]) :].casefold()
    for part in parts[1:]:
        names = {part.casefold(), US_STATES.get(part.upper(), part).casefold()}
        if not any(re.search(rf"(?<![\w]){re.escape(n)}(?![\w])", rest) for n in names):
            return False
    return True


def check_transform(original: str, transformed: str, kind: str) -> GuardrailDecision:
    """A replanned value may only re-format its cited fact; it may not introduce new information."""
    if kind == "phone":
        ok = _nanp(original) is not None and _nanp(original) == _nanp(transformed)
    elif kind == "option":
        ok = re.match(rf"\s*{re.escape(original.strip())}(?![\w])", transformed, re.I) is not None and bool(original.strip())
    elif kind == "place":
        ok = _same_place(original, transformed)
    elif kind == "case":
        ok = original.casefold() == transformed.casefold()
    elif kind == "split_name":
        ok = transformed in original.split()
    else:
        ok = original == transformed
    return GuardrailDecision(ok, "provenance", f"transform {kind} {'preserves' if ok else 'changes'} the cited fact")


# CAPMAP:END guardrail.provenance
