"""Render an ATS-friendly one-page resume PDF from profile facts, plus a per-line provenance manifest.

Format rules (docs/RESUME_FORMAT.md), chosen because applicant-tracking parsers read plain, single-column text:
  1. Single column, top-to-bottom reading order; no tables, columns, images, icons, headers or footers.
  2. Standard font (Helvetica): name 16 pt bold, section headings 11 pt bold UPPERCASE, body 10 pt.
  3. Fixed section order: NAME, contact line, EDUCATION, EXPERIENCE, PROJECTS, SKILLS.
  4. Contact line: email | phone | location | LinkedIn, separated by " | ".
  5. Entries: "Title, Organization, Dates" on one line, then "- " bullets (ASCII hyphen).
  6. One page, uncompressed text layer (machine-extractable), file name First_Last_Resume.pdf.
  7. Every line is copied from a cited fact; the manifest maps line -> fact IDs.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from applyguard.memory.facts import Profile

SECTION_ORDER = ("EDUCATION", "EXPERIENCE", "PROJECTS", "SKILLS")
PAGE_HEIGHT, TOP, BOTTOM, LEFT, MAX_CHARS = 792, 740, 54, 54, 105


@dataclass(frozen=True)
class Line:
    text: str
    style: str  # name | contact | heading | entry | bullet | body
    fact_ids: tuple[str, ...]


def _phone_display(e164: str) -> str:
    digits = re.sub(r"\D", "", e164)[-10:]
    return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}" if len(digits) == 10 else e164


def _wrap(text: str, width: int) -> list[str]:
    words, lines, current = text.split(), [], ""
    for word in words:
        if len(current) + len(word) + 1 > width and current:
            lines.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
    return [*lines, current] if current else lines


# CAPMAP:BEGIN feature.resume_builder
def resume_lines(profile: Profile) -> list[Line]:
    facts = {f.key: f for f in profile.facts}
    lines: list[Line] = []
    if "full_name" not in facts or "email" not in facts:
        raise ValueError("a resume needs full_name and email facts")
    lines.append(Line(facts["full_name"].value, "name", (facts["full_name"].id,)))
    contact = [(facts[k].value if k != "phone_e164" else _phone_display(facts[k].value), facts[k].id) for k in ("email", "phone_e164", "location", "linkedin_url") if k in facts]
    lines.append(Line(" | ".join(v for v, _ in contact), "contact", tuple(i for _, i in contact)))
    education = [f for k, f in sorted(facts.items()) if k.startswith("degree_")]
    if education:
        lines.append(Line("EDUCATION", "heading", ()))
        lines += [Line(f.value, "entry", (f.id,)) for f in sorted(education, key=lambda f: f.id)]
    for heading, prefix in (("EXPERIENCE", "experience_"), ("PROJECTS", "project_")):
        entries = sorted((f for k, f in facts.items() if re.fullmatch(rf"{prefix}\d+", k)), key=lambda f: f.key)
        if not entries:
            continue
        lines.append(Line(heading, "heading", ()))
        for entry in entries:
            lines.append(Line(entry.value, "entry", (entry.id,)))
            bullets = sorted((f for k, f in facts.items() if k.startswith(f"{entry.key}_bullet_")), key=lambda f: f.key)
            for bullet in bullets:
                for i, chunk in enumerate(_wrap(bullet.value, MAX_CHARS - 4)):
                    lines.append(Line(("- " if i == 0 else "  ") + chunk, "bullet", (bullet.id,)))
    if profile.skills:
        lines.append(Line("SKILLS", "heading", ()))
        text = ", ".join(s.value for s in profile.skills)
        for chunk in _wrap(text, MAX_CHARS):
            lines.append(Line(chunk, "body", tuple(s.id for s in profile.skills if s.value in chunk)))
    return lines


def _pdf_escape(text: str) -> bytes:
    return text.encode("latin-1", "replace").replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


STYLE = {"name": ("F2", 16, 22), "contact": ("F1", 10, 20), "heading": ("F2", 11, 16), "entry": ("F2", 10, 14), "bullet": ("F1", 10, 13), "body": ("F1", 10, 13)}


def render_pdf(lines: list[Line]) -> bytes:
    """Write a single-page PDF with an uncompressed text layer (so ATS parsers and our validator can read it)."""
    ops, y = [], TOP
    for line in lines:
        font, size, lead = STYLE[line.style]
        if line.style == "heading":
            y -= 6
        if y < BOTTOM:
            raise ValueError("resume exceeds one page; shorten the profile")
        ops.append(b"BT /%s %d Tf %d %d Td (%s) Tj ET" % (font.encode(), size, LEFT, y, _pdf_escape(line.text)))
        if line.style == "heading":
            ops.append(b"%d %d m %d %d l 0.5 w S" % (LEFT, y - 3, 612 - LEFT, y - 3))
        y -= lead
    stream = b"\n".join(ops)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R /F2 6 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R /Info << /Title (Resume) /Producer (ApplyGuard) >> >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)


def file_name(profile: Profile) -> str:
    name = next(f.value for f in profile.facts if f.key == "full_name")
    return "_".join(re.findall(r"[A-Za-z]+", name)) + "_Resume.pdf"


def build_resume(profile: Profile, out_dir: Path) -> Path:
    """Write the PDF and `<name>.manifest.json` (line -> fact IDs). Returns the PDF path."""
    lines = resume_lines(profile)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / file_name(profile)
    path.write_bytes(render_pdf(lines))
    path.with_suffix(".manifest.json").write_text(json.dumps([{"text": line.text, "style": line.style, "facts": list(line.fact_ids)} for line in lines], indent=2) + "\n")
    return path


# CAPMAP:END feature.resume_builder
