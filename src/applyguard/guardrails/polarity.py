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
