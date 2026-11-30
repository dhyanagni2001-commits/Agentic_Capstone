"""Upload guardrail: only the profile's approved resume PDF can be attached."""

from pathlib import Path

from applyguard.guardrails import GuardrailDecision


# CAPMAP:BEGIN guardrail.uploads
def validate_upload(path: Path, approved: Path, max_bytes: int = 5_000_000) -> GuardrailDecision:
    try:
        if path.is_symlink():
            return GuardrailDecision(False, "uploads", "symlinks are not uploadable")
        allowed = path.resolve() == approved.resolve() and path.suffix.lower() == ".pdf" and path.stat().st_size <= max_bytes and path.read_bytes()[:5] == b"%PDF-"
    except OSError:
        allowed = False
    return GuardrailDecision(allowed, "uploads", "approved PDF" if allowed else "only the approved resume PDF may be uploaded")


# CAPMAP:END guardrail.uploads
