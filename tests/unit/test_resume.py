from pathlib import Path

from applyguard.memory.facts import load_profile
from applyguard.resume.builder import build_resume, render_pdf, resume_lines
from applyguard.resume.validate import check_resume, extract_text_lines

PROFILE = load_profile(Path("profile/profile.example.yaml"))


def test_generated_resume_follows_ats_format(tmp_path):
    path = build_resume(PROFILE, tmp_path)
    assert path.name == "Alex_Morgan_Resume.pdf"
    decision = check_resume(path, PROFILE)
    assert decision.allowed, decision.reason
    lines = extract_text_lines(path.read_bytes())
    assert lines[0] == "Alex Morgan" and "alex.morgan@example.com" in lines[1]
    assert [line for line in lines if line in {"EDUCATION", "EXPERIENCE", "PROJECTS", "SKILLS"}] == ["EDUCATION", "EXPERIENCE", "PROJECTS", "SKILLS"]
    assert path.with_suffix(".manifest.json").exists()


def test_every_resume_line_cites_a_fact():
    for line in resume_lines(PROFILE):
        assert line.style == "heading" or line.fact_ids


def test_validator_rejects_fabricated_or_misordered_resume(tmp_path):
    lines = resume_lines(PROFILE)
    from applyguard.resume.builder import Line

    fabricated = [*lines[:-1], Line("Python, Kubernetes, Rust", "body", ("S001",))]
    bad = tmp_path / "Alex_Morgan_Resume.pdf"
    bad.write_bytes(render_pdf(fabricated))
    assert "kubernetes" in check_resume(bad, PROFILE).reason
    skills_first = [lines[0], lines[1], *[line for line in lines if line.text in {"SKILLS"}], *[line for line in lines[2:] if line.text != "SKILLS"]]
    bad.write_bytes(render_pdf(skills_first))
    assert "sections must be" in check_resume(bad, PROFILE).reason


def test_validator_rejects_non_pdf_and_bad_name(tmp_path):
    other = tmp_path / "resume final v3.pdf"
    other.write_bytes(b"not a pdf")
    reason = check_resume(other, PROFILE).reason
    assert "not a PDF" in reason and "file name" in reason
