"""N1 Claim Ledger (output filter for generated free text).

Each sentence of a generated answer is a claim. A claim is `entailed` only if it cites at least one known
fact ID and every content word in it appears in the cited facts (a conservative lexical-entailment check;
function words are allowed). Anything else is `neutral` and the answer is withheld from the form and routed
to the human instead. Offline and deterministic; no model call.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass

from applyguard.errors import GuardrailBlocked

FUNCTION_WORDS = {
    "a",
    "an",
    "and",
    "the",
    "is",
    "am",
    "are",
    "was",
    "i",
    "my",
    "me",
    "of",
    "in",
    "at",
    "as",
    "to",
    "for",
    "with",
    "on",
    "by",
    "background",
    "includes",
    "include",
    "verified",
    "completing",
    "worked",
    "skills",
    "currently",
    "have",
    "hold",
}
CITATION = re.compile(r"\[([FS]\d+[a-z]?)\]")


@dataclass(frozen=True)
class Claim:
    text: str
    cited_ids: tuple[str, ...]
    label: str
    unsupported: tuple[str, ...] = ()


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[\w@.+-]+", text.casefold()) if any(c.isalnum() for c in t)}


# CAPMAP:BEGIN guardrail.claim_ledger
def verify_claims(answer: str, facts: Mapping[str, str]) -> list[Claim]:
    claims = []
    for sentence in filter(None, (s.strip() for s in re.split(r"(?<=[.!?])\s+", answer))):
        ids = tuple(CITATION.findall(sentence))
        valid_ids = bool(ids) and all(i in facts for i in ids)
        claim_tokens = {t.strip(".") for t in _tokens(CITATION.sub("", sentence))} - {""}
        evidence = {t.strip(".") for fact_id in ids for t in _tokens(facts.get(fact_id, ""))}
        unsupported = tuple(sorted(claim_tokens - evidence - FUNCTION_WORDS))
        supported = valid_ids and bool(evidence) and not unsupported
        claims.append(Claim(sentence, ids, "entailed" if supported else "neutral", unsupported))
    return claims


def require_entailed(answer: str, facts: Mapping[str, str]) -> list[Claim]:
    claims = verify_claims(answer, facts)
    if not claims or any(c.label != "entailed" for c in claims):
        bad = next((c for c in claims if c.label != "entailed"), None)
        raise GuardrailBlocked(f"claim_ledger: unsupported sentence{': ' + ', '.join(bad.unsupported[:5]) if bad and bad.unsupported else ''}")
    return claims


# CAPMAP:END guardrail.claim_ledger
