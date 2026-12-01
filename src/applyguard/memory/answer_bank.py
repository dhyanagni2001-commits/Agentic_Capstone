"""Human-approved answer bank: cross-session memory that is reused in later applications.

Write policy (memory-poisoning defence): entries are written only in `record_outcome` after a human approved
and the application was submitted, never from posting text or LLM output, and never if the answer itself
trips the injection detector or the field is forbidden/sensitive.
"""

import json
import re

from applyguard.guardrails.field_policy import tokenize
from applyguard.guardrails.injection import detect_injection
from applyguard.guardrails.polarity import is_negated
from applyguard.memory.db import Database

STOPWORDS = {
    "a",
    "an",
    "the",
    "you",
    "your",
    "are",
    "is",
    "be",
    "would",
    "will",
    "do",
    "does",
    "to",
    "for",
    "of",
    "in",
    "this",
    "role",
    "position",
    "job",
    "please",
    "if",
    "we",
    "our",
    "with",
    "and",
    "or",
    "at",
    "on",
    "any",
    "us",
}


def normalize_question(text: str) -> str:
    words = [w.removesuffix("s") if len(w) > 4 else w for w in tokenize(text).split() if w not in STOPWORDS]
    return " ".join(sorted(set(words)))


def similarity(a: str, b: str) -> float:
    left, right = set(a.split()), set(b.split())
    return len(left & right) / len(left | right) if left and right else 0.0


# CAPMAP:BEGIN feature.long_term_memory.answer_bank
class AnswerBank:
    def __init__(self, db: Database, min_similarity: float = 0.6):
        self.db, self.min_similarity = db, min_similarity

    def lookup(self, question: str, field_type: str | None = None) -> dict | None:
        """Return the best prior human-approved answer for a paraphrase of `question`, or None."""
        key = normalize_question(question)
        if not key:
            return None
        best: dict | None = None
        with self.db.connect() as db:
            rows = db.execute("SELECT id,question,answer,normalized,field_type FROM answer_bank").fetchall()
        negated = is_negated(question)
        for row in rows:
            if is_negated(row["question"]) != negated:
                # "Can you work WITHOUT sponsorship?" -> Yes must never answer "Will you require sponsorship?":
                # the word sets overlap but the meaning is inverted, so opposite-polarity entries are never reused.
                continue
            score = similarity(key, row["normalized"] or normalize_question(row["question"]))
            if score >= self.min_similarity and (best is None or score > best["similarity"]):
                best = {"id": row["id"], "question": row["question"], "answer": row["answer"], "similarity": round(score, 3)}
        if best:
            with self.db.connect() as db:
                db.execute("UPDATE answer_bank SET uses=uses+1 WHERE id=?", (best["id"],))
        return best

    def store_approved(self, application_id: str, question: str, answer: str, field_type: str, category: str) -> bool:
        """Store one approved human answer. Returns False when the write policy refuses it."""
        if category in {"forbidden", "sensitive", "upload"} or not answer.strip() or len(answer) > 5_000:
            return False
        if detect_injection(answer, "answer_bank")["flagged"] or detect_injection(question, "answer_bank")["flagged"]:
            self.db.audit(application_id, "guardrail", "answer_bank_write", "block", {"question": question[:200], "reason": "injection pattern"})
            return False
        with self.db.connect() as db:
            db.execute(
                "INSERT INTO answer_bank(question,answer,source_ids,normalized,application_id,field_type) VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(question) DO UPDATE SET answer=excluded.answer,source_ids=excluded.source_ids,approved_at=CURRENT_TIMESTAMP,application_id=excluded.application_id",
                (question[:2000], answer, json.dumps([f"approval:{application_id}"]), normalize_question(question), application_id, field_type),
            )
        self.db.audit(application_id, "agent", "answer_bank_write", "allow", {"question": question[:200]})
        return True

    def all(self) -> list[dict]:
        with self.db.connect() as db:
            return [dict(r) for r in db.execute("SELECT id,question,answer,uses,approved_at FROM answer_bank ORDER BY id")]


# CAPMAP:END feature.long_term_memory.answer_bank


def is_question_like(label: str) -> bool:
    return bool(re.search(r"\?|willing|how did|why|describe|tell us|are you|do you|have you", label, re.I))
