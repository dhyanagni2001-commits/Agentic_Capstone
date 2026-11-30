"""N3 calibrated asking: a per-field confidence score; below ASK_THRESHOLD the agent asks the human."""

BASE = {"fact": 0.98, "default": 0.95, "answer_bank": 0.9, "human": 1.0, "llm": 0.3, "none": 0.0}


# CAPMAP:BEGIN feature.confidence
def score_field(source: str, exact_key_match: bool = True, injection_flagged: bool = False, similarity: float = 1.0, transformed: bool = False) -> float:
    score = BASE.get(source, 0.0)
    if not exact_key_match:
        score -= 0.2
    if injection_flagged:
        score -= 0.15
    if source == "answer_bank":
        score -= (1.0 - similarity) * 0.5
    if transformed:
        score -= 0.05
    return round(max(0.0, min(1.0, score)), 3)


# CAPMAP:END feature.confidence
