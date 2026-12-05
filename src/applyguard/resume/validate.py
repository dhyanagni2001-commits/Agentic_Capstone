"""Resume format checker: the same rules an ATS parser relies on, plus a no-fabrication check against facts."""

import re
from pathlib import Path

from applyguard.guardrails import GuardrailDecision
from applyguard.memory.facts import Profile
from applyguard.resume.builder import SECTION_ORDER

TEXT_OP = re.compile(rb"\((?P<text>(?:\\.|[^\\)])*)\)\s*Tj")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
PHONE = re.compile(r"\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}")


def extract_text_lines(pdf: bytes) -> list[str]:
    """Pull text lines from an uncompressed PDF text layer (what a simple ATS parser can read)."""
    out = []
    for match in TEXT_OP.finditer(pdf):
        raw = match.group("text")
        out.append(re.sub(rb"\\(.)", rb"\1", raw).decode("latin-1"))
    return out


# CAPMAP:BEGIN guardrail.resume_format
def check_resume(path: Path, profile: Profile) -> GuardrailDecision:
    problems: list[str] = []
    try:
        pdf = path.read_bytes()
    except OSError:
        return GuardrailDecision(False, "resume_format", "resume file is unreadable")
    if not pdf.startswith(b"%PDF-"):
        problems.append("not a PDF")
    if pdf.count(b"/Type /Page ") + pdf.count(b"/Type /Page>") > 1 or b"/Count 1" not in pdf:
        problems.append("must be exactly one page")
    if not re.fullmatch(r"[A-Za-z]+(_[A-Za-z]+)+_Resume\.pdf", path.name):
        problems.append("file name must be First_Last_Resume.pdf")
    lines = extract_text_lines(pdf)
    if not lines:
        problems.append("no extractable text layer (scanned/image resumes are unreadable to ATS parsers)")
    facts = {f.key: f.value for f in profile.facts}
    if lines and lines[0] != facts.get("full_name"):
        problems.append("first line must be the candidate name")
    contact = lines[1] if len(lines) > 1 else ""
    email = facts.get("email")
    if not EMAIL.search(contact) or not email or email not in contact:
        problems.append("contact line must contain the profile email")
    if "phone_e164" in facts and not PHONE.search(contact):
        problems.append("contact line must contain a phone number")
    headings = [line for line in lines if line.isupper() and line.strip() in SECTION_ORDER]
    if [h for h in SECTION_ORDER if h in headings] != headings or not {"EDUCATION", "EXPERIENCE", "SKILLS"} <= set(headings):
        problems.append(f"sections must be {', '.join(SECTION_ORDER)} in order (EDUCATION, EXPERIENCE, SKILLS required)")
    # No fabrication: every content word on the resume must appear in some fact.
    vocabulary = {w for v in [*facts.values(), *(s.value for s in profile.skills)] for w in re.findall(r"[a-z0-9]+", v.casefold())}
    vocabulary |= set(re.findall(r"[a-z0-9]+", " ".join(SECTION_ORDER).casefold()))
    vocabulary |= set(re.findall(r"\d+", " ".join(re.sub(r"\D", "", v) for v in facts.values())))
    unsupported = sorted({w for line in lines[2:] for w in re.findall(r"[a-z0-9]+", line.casefold())} - vocabulary)
    if unsupported:
        problems.append(f"text not traceable to profile facts: {', '.join(unsupported[:8])}")
    ok = not problems
    return GuardrailDecision(ok, "resume_format", "ATS format ok" if ok else "; ".join(problems))


# CAPMAP:END guardrail.resume_format
