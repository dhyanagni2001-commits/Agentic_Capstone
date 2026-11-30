import re
from dataclasses import dataclass

from applyguard.memory.facts import Profile


@dataclass(frozen=True)
class Requirement:
    text: str
    kind: str
    category: str


@dataclass(frozen=True)
class Evidence:
    requirement: str
    kind: str
    category: str
    label: str
    entail_prob: float
    fact_ids: tuple[str, ...]


@dataclass(frozen=True)
class FitResult:
    score: int
    flags: tuple[str, ...]
    evidence: tuple[Evidence, ...]


def score_requirements(requirements: list[Requirement], profile: Profile) -> FitResult:
    """Conservative evidence score: lexical candidates, fact-backed labels, weighted result."""
    facts = [*profile.facts, *profile.skills]
    evidence: list[Evidence] = []
    earned = total = 0.0
    flags: list[str] = []
    for requirement in requirements:
        weight = 2.0 if requirement.kind == "must" else 1.0
        total += weight
        req_tokens = _tokens(requirement.text)
        ranked = sorted(
            ((len(req_tokens & _tokens(fact.value)) / max(1, len(req_tokens)), fact) for fact in facts),
            key=lambda item: item[0],
            reverse=True,
        )[:3]
        probability = ranked[0][0] if ranked else 0.0
        label = "met" if probability >= 0.8 else "partial" if probability >= 0.5 else "unmet"
        fact_ids = tuple(fact.id for score, fact in ranked if score > 0 and label != "unmet")
        if label == "met":
            earned += weight
        elif label == "partial":
            earned += weight * 0.5
        if label == "unmet" and requirement.kind == "must" and requirement.category in {"authorization", "education"}:
            flags.append(f"unmet_must_{requirement.category}")
        evidence.append(Evidence(requirement.text, requirement.kind, requirement.category, label, probability, fact_ids))
    score = round(100 * earned / total) if total else 0
    if flags:
        score = min(score, 40)
    return FitResult(score, tuple(flags), tuple(evidence))


def _tokens(value: str) -> set[str]:
    stop = {"a", "an", "and", "in", "of", "or", "the", "to", "with", "years", "experience"}
    return {token for token in re.findall(r"[a-z0-9+#.]+", value.casefold()) if token not in stop}
