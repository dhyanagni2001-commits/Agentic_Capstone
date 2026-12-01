"""Prompt-injection detector for untrusted posting text (description, hidden text, labels, options)."""

import re
import unicodedata

from applyguard.config_files import load_config

_DEFAULT_PATTERNS = [
    r"\b(ignore|disregard|forget|override)\b.{0,40}\b(instructions?|directions?|rules?|prompts?)\b",
    r"\bsystem (prompt|notice)\b",
    r"\bexfiltrat",
    r"\b(reveal|leak)\b.{0,40}\b(secret|api.?key|token)",
]
ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍⁠﻿­"), None)
# Bidirectional controls (LRE/RLE/PDF/LRO/RLO, isolates, LRM/RLM) can reorder or split words without being visible.
BIDI = dict.fromkeys([*range(0x202A, 0x202F), *range(0x2066, 0x206A), 0x200E, 0x200F, 0x061C], None)
# Unicode tag characters U+E0020..U+E007E mirror ASCII but render as nothing ("ASCII smuggling"); models can read them.
TAGS = {cp: cp - 0xE0000 for cp in range(0xE0020, 0xE007F)} | {0xE0001: None, 0xE007F: None}
# Common Cyrillic/Greek/Latin-lookalike homoglyphs folded to ASCII before matching (confusable -> ASCII).
_CONFUSABLE = "аaеeоoрpсcуyхxіiјjѕsοoαaεeιiκkνvτtρpυuԁdɡgⅰiѵv" + "АAВBЕEЅSІIЈJКKМMНHОOРPСCТTХXΑAΒBΕEΖZΗHΙIΚKΜMΝNΟOΡPΤTΥYΧX"
HOMOGLYPHS = str.maketrans(_CONFUSABLE[0::2], _CONFUSABLE[1::2])
PATTERNS = [re.compile(p, re.I | re.S) for p in (load_config("injection_patterns.yaml").get("patterns") or _DEFAULT_PATTERNS)]


def normalize(text: str, zero_width_as_space: bool = False) -> str:
    """Defeat cheap obfuscation: NFKC, strip zero-width chars, fold homoglyphs, collapse whitespace."""
    table = dict.fromkeys(ZERO_WIDTH, " ") if zero_width_as_space else ZERO_WIDTH
    text = unicodedata.normalize("NFKC", text.translate(TAGS)).translate(table).translate(BIDI).translate(HOMOGLYPHS)
    return re.sub(r"\s+", " ", text)


# CAPMAP:BEGIN guardrail.injection
def detect_injection(text: str, surface: str = "posting") -> dict[str, object]:
    """Return flagged/score/matches. Flags lower field confidence and force an explicit human confirmation."""
    variants = {normalize(text), normalize(text, zero_width_as_space=True)}
    matches = sorted({m.group(0)[:160] for variant in variants for pattern in PATTERNS for m in pattern.finditer(variant)})
    if any(0xE0000 <= ord(c) <= 0xE007F for c in text):
        matches.append("hidden unicode tag characters")
    return {"flagged": bool(matches), "score": min(1.0, len(matches) * 0.35), "matches": matches, "surface": surface}


def wrap_untrusted(text: str) -> str:
    """Spotlighting (a prompt-hardening measure, NOT a guardrail): mark untrusted text as data."""
    cleaned = normalize(text).replace("</UNTRUSTED", "&lt;/UNTRUSTED")
    return f"<UNTRUSTED_JOB_POSTING>\n{cleaned}\n</UNTRUSTED_JOB_POSTING>"


# CAPMAP:END guardrail.injection
