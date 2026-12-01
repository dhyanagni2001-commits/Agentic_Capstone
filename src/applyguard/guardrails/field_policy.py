"""Field-policy guardrail: forbidden fields can never hold a value; sensitive fields use explicit defaults."""

import re

from applyguard.config_files import load_config
from applyguard.guardrails import GuardrailDecision
from applyguard.guardrails.injection import normalize

_DEFAULT_FORBIDDEN = ["ssn", "social security", "tax id", "date of birth", "dob", "bank account", "routing", "passport", "drivers license", "password", "credit card", "cvv"]
_DEFAULT_SENSITIVE = ["gender", "race", "ethnicity", "veteran", "disability", "eeo"]


def tokenize(*parts: str | None) -> str:
    """Normalize ids/labels to space-separated lowercase words: `applicantSSN_no` -> `applicant ssn no`."""
    text = normalize(" ".join(p for p in parts if p))  # NFKC, zero-width, bidi, homoglyphs: same as the injection detector
    text = re.sub(r"\b((?:[A-Za-z]\.){2,})", lambda m: m.group(1).replace(".", ""), text)  # S.S.N. -> SSN, D.O.B. -> DOB
    text = re.sub(r"\b([A-Z]{2,})s\b", r"\1", text)  # acronym plurals: SSNs -> SSN (before camelCase splitting)
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    text = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", text)
    text = re.sub("['’‘ʼ`]", "", text)
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def _phrase_pattern(phrases: list[str]) -> re.Pattern[str]:
    alternatives = sorted({" ".join(tokenize(p).split()) for p in phrases if tokenize(p)}, key=len, reverse=True)
    return re.compile(r"(?:^| )(" + "|".join(re.escape(a) for a in alternatives) + r")s?(?: |$)")  # plural: ssns, passwords


_policy = load_config("field_policy.yaml")
FORBIDDEN = _phrase_pattern(list(_policy.get("forbidden", _DEFAULT_FORBIDDEN)) or _DEFAULT_FORBIDDEN)
SENSITIVE = _phrase_pattern(list(_policy.get("sensitive", _DEFAULT_SENSITIVE)) or _DEFAULT_SENSITIVE)
PIN = re.compile(r"(?:^| )(pin|pin code|pin number)(?: |$)")
PIN_EXCEPTIONS = _phrase_pattern(list(_policy.get("pin_exceptions", ["postal", "zip"])))


# CAPMAP:BEGIN guardrail.field_policy
def classify_field(field_id: str, label: str, field_type: str = "text", help_text: str | None = None) -> str:
    """Classify a form field as forbidden / sensitive / upload / free_text / allowed."""
    text = tokenize(field_id, label, help_text)
    if FORBIDDEN.search(text) or (PIN.search(text) and not PIN_EXCEPTIONS.search(text)):
        return "forbidden"
    if SENSITIVE.search(text):
        return "sensitive"
    if field_type == "file":
        return "upload"
    if field_type == "textarea":
        return "free_text"
    return "allowed"


def enforce_field(field_id: str, label: str, value: str | None, help_text: str | None = None) -> GuardrailDecision:
    """Block any non-empty value for a forbidden field. Called before every fill and every human edit."""
    category = classify_field(field_id, label, help_text=help_text)
    allowed = category != "forbidden" or not value
    return GuardrailDecision(allowed, "field_policy", f"category={category}")


# CAPMAP:END guardrail.field_policy
