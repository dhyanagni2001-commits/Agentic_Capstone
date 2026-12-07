"""Polarity: is a question asked in the negative ("Can you work WITHOUT sponsorship?")?

Shared by the plan node (a yes/no fact may not be copied onto a negated question) and the answer bank
(an answer to a negated question may not be reused for the positive one, or the reverse).
"""

import re

NEGATION = re.compile(r"\b(without|not|never|no longer|unable|cannot|can't|won't|don't|doesn't|isn't|aren't)\b|n't\b", re.I)


def is_negated(text: str | None) -> bool:
    if not text:
        return False
    return NEGATION.search(text.replace("’", "'")) is not None


YES_NO = {"yes", "no"}
_GENERIC = {"answer", "yes", "no", "is", "the", "a", "an", "to", "of", "in", "for", "you", "are", "do", "your", "our"}


def _stems(text: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[a-z]+", text.casefold().replace("_", " ")) if w not in _GENERIC and len(w) > 2}


def yes_no_fits(fact_key: str, fact_value: str, label: str) -> bool:
    """A bare Yes/No fact answers only its own question: the field label must share a topic word with the
    fact's key ("work_authorization_answer" fits "Are you legally authorized to work...", not "Are you located in the US?")."""
    if fact_value.strip().casefold() not in YES_NO:
        return True
    return bool(_stems(fact_key) & _stems(label))
