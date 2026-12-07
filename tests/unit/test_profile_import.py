"""Profile import: resume/GitHub -> proposed facts -> code grounding check -> human approval -> profile.yaml."""

import io
import re
import zipfile
from pathlib import Path

import httpx
import pytest

from applyguard import profile_import as pi
from applyguard.errors import InvalidInput
from applyguard.llm import FakeProvider
from applyguard.memory.facts import load_profile
from applyguard.resume.builder import build_resume, resume_lines

PERSONA = load_profile(Path("profile/profile.example.yaml"))


@pytest.fixture
def persona_pdf(tmp_path) -> bytes:
    return build_resume(PERSONA, tmp_path).read_bytes()


async def _propose(text: str) -> list[pi.Proposal]:
    raw, _, _ = await FakeProvider().complete("extract_facts", {"resume": text}, "")
    return pi.check_proposals(raw, text)


async def test_round_trip_of_an_ats_resume_recovers_every_line(persona_pdf):
    text = pi.text_from_upload("Alex_Morgan_Resume.pdf", persona_pdf)
    proposals = await _propose(text)
    assert proposals and all(p.grounded for p in proposals)
    profile = pi.build_profile([(p.key, p.value) for p in proposals], PERSONA)
    rebuilt = [line.text for line in resume_lines(profile)]
    original = [line.text for line in resume_lines(PERSONA)]
    assert rebuilt == original  # same resume, line for line, from imported facts


@pytest.mark.parametrize(
    ("key", "value", "ok"),
    [
        ("experience_1", "Software Engineer, Example Labs, 2024 to 2025", True),
        ("experience_1", "Senior Software Engineer, Example Labs, 2024 to 2025", False),  # inflated title
        ("experience_1_bullet_1", "Built Python data pipelines that processed 20 million events per day", False),  # changed number
        ("phone_e164", "+1 213-555-0142", True),
        ("phone_e164", "+1 213-555-9999", False),
        ("skill", "Kubernetes", False),  # not in the resume
        ("email", "", False),
    ],
)
def test_grounding_flags_anything_not_copied_from_the_resume(persona_pdf, key, value, ok):
    text = pi.text_from_upload("r.pdf", persona_pdf)
    assert pi.grounded(key, value, text) is ok


def test_invented_facts_are_flagged_and_forbidden_keys_dropped():
    text = "Alex Morgan\nalex@example.com\nSKILLS\nPython, SQL"
    raw = {
        "facts": [
            {"key": "full_name", "value": "Alex Morgan"},
            {"key": "skill", "value": "Python"},
            {"key": "skill", "value": "python"},  # duplicate
            {"key": "skill", "value": "Rust"},  # invented
            {"key": "ssn", "value": "123-45-6789"},  # not an allowed key
            {"key": "work_authorization_answer", "value": "Yes"},  # yes/no answers are never imported
            {"key": "experience_1_bullet_1; DROP", "value": "x"},
            "not a dict",
        ]
    }
    out = pi.check_proposals(raw, text)
    assert [(p.key, p.value, p.grounded) for p in out] == [("full_name", "Alex Morgan", True), ("skill", "Python", True), ("skill", "Rust", False)]
    assert "NOT found" in out[-1].evidence


def test_docx_and_text_uploads():
    body = "<w:document><w:body><w:p><w:r><w:t>Alex Morgan</w:t></w:r></w:p><w:p><w:r><w:t>alex@example.com &amp; more text here</w:t></w:r></w:p></w:body></w:document>"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", body)
    assert pi.text_from_upload("cv.docx", buffer.getvalue()).splitlines()[:2] == ["Alex Morgan", "alex@example.com & more text here"]
    assert pi.text_from_upload("cv.txt", b"Alex Morgan\nalex@example.com, Los Angeles").startswith("Alex Morgan")


@pytest.mark.parametrize(
    ("name", "data", "message"),
    [
        ("cv.pdf", b"", "empty"),
        ("cv.pdf", b"x" * (pi.MAX_UPLOAD_BYTES + 1), "5 MB"),
        ("cv.exe", b"MZ" + b"x" * 100, "upload a .pdf"),
        ("cv.docx", b"not a zip file at all, really", "could not be read"),
        ("cv.txt", b"short", "no text"),
    ],
)
def test_bad_uploads_are_refused(name, data, message):
    with pytest.raises(InvalidInput, match=message):
        pi.text_from_upload(name, data)


def _github(repos: list[dict], status: int = 200) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.host == "api.github.com"
        return httpx.Response(status, json=repos)

    return httpx.MockTransport(handler)


async def test_github_projects_skip_forks_and_empty_repos():
    repos = [
        {"name": "fork", "description": "someone else's", "fork": True, "stargazers_count": 99},
        {"name": "no-desc", "description": None, "fork": False},
        {"name": "applyguard", "description": "Guarded job agent", "language": "Python", "fork": False, "stargazers_count": 3, "html_url": "https://github.com/u/applyguard"},
        {"name": "dots", "description": "My dotfiles", "language": None, "fork": False, "stargazers_count": 0},
    ]
    out = await pi.github_projects("@octo-user", transport=_github(repos))
    assert [(p.key, p.value) for p in out] == [
        ("github_url", "https://github.com/octo-user"),
        ("project_1", "applyguard, GitHub project"),
        ("project_1_bullet_1", "Guarded job agent"),
        ("project_1_bullet_2", "Built with Python"),
        ("project_2", "dots, GitHub project"),
        ("project_2_bullet_1", "My dotfiles"),
    ]


@pytest.mark.parametrize("name", ["", "bad name", "a" * 40, "../etc", "-x"])
async def test_github_username_is_validated_before_any_request(name):
    with pytest.raises(InvalidInput):
        await pi.github_projects(name, transport=_github([]))


async def test_github_unknown_user():
    with pytest.raises(InvalidInput, match="no GitHub user"):
        await pi.github_projects("nobody", transport=_github([], status=404))


def test_github_projects_are_numbered_after_resume_projects():
    resume = [pi.Proposal("project_1", "ApplyGuard, 2026", "resume", True, ""), pi.Proposal("github_url", "https://github.com/a", "resume", True, "")]
    github = [
        pi.Proposal("github_url", "https://github.com/a", "github", True, ""),
        pi.Proposal("project_1", "x, GitHub project", "github", True, ""),
        pi.Proposal("project_1_bullet_1", "d", "github", True, ""),
    ]
    assert [p.key for p in pi.merge(resume, github)] == ["project_1", "github_url", "project_2", "project_2_bullet_1"]


def test_build_profile_rules():
    with pytest.raises(InvalidInput, match="email"):
        pi.build_profile([("full_name", "A B")])
    with pytest.raises(InvalidInput, match="only one value for: location"):
        pi.build_profile([("full_name", "A B"), ("email", "a@b.co"), ("location", "LA"), ("location", "SF")])
    profile = pi.build_profile([("full_name", "A B"), ("email", "a@b.co"), ("skill", "Python")], PERSONA)
    assert [f.id for f in profile.facts] == ["F001", "F002"] and profile.skills[0].id == "S001"
    assert not any(f.key.endswith("_answer") for f in profile.facts)  # the persona's yes/no answers are not copied
    assert profile.never_fill == PERSONA.never_fill and "uploads" not in pi.profile_yaml(profile)


# ---------------------------------------------------------------- web flow
def _client() -> httpx.AsyncClient:
    from applyguard.api.main import app

    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _login(c: httpx.AsyncClient) -> str:
    assert (await c.post("/login", data={"username": "admin", "password": "applyguard"})).status_code == 303
    return (await c.get("/api/csrf")).json()["csrf"]


async def test_web_import_review_approve_download(persona_pdf, monkeypatch, tmp_path):
    from applyguard.api import main

    monkeypatch.setattr(main.settings, "runs_dir", tmp_path)
    original = main.workflow.llm.call

    async def llm_that_invents_one(kind, variables, **kw):
        out = await original(kind, variables, **kw)
        out["facts"].append({"key": "skill", "value": "Kubernetes"})  # not in the resume
        return out

    monkeypatch.setattr(main.workflow.llm, "call", llm_that_invents_one)
    async with _client() as c:
        csrf = await _login(c)
        assert "enctype='multipart/form-data'" in (await c.get("/profile/import")).text
        response = await c.post("/profile/import", data={"csrf": csrf}, files={"resume": ("Alex_Morgan_Resume.pdf", persona_pdf, "application/pdf")})
        assert response.status_code == 303
        review_url = response.headers["location"]
        assert review_url.startswith("/profile/import/"), review_url
        page = (await c.get(review_url)).text
        assert "1 could not be found in your resume" in page
        rows = re.findall(r"name='keep_(\d+)' value='1' aria-label='keep ([^']+)'( checked)?", page)
        kubernetes = next(i for i, (_, _, _) in enumerate(rows) if "value='Kubernetes'" in page.split(f"name='value_{i}'")[1][:40])
        assert rows[kubernetes][2] == ""  # unticked by default
        form = {"csrf": csrf}
        for index, _, checked in rows:
            if checked:
                form[f"keep_{index}"] = "1"
            form[f"value_{index}"] = page.split(f"name='value_{index}' value='")[1].split("'")[0]
        saved = await c.post(f"{review_url}/approve", data=form)
        assert saved.status_code == 200 and "Profile saved" in saved.text and "Kubernetes" not in saved.text
        download = await c.get(f"{review_url}/profile.yaml")
        assert download.status_code == 200
    path = tmp_path / "profile.yaml"
    path.write_bytes(download.content)
    assert {s.value for s in load_profile(path).skills} == {s.value for s in PERSONA.skills}


async def test_web_import_errors_and_limits(monkeypatch, tmp_path):
    from applyguard.api import main

    monkeypatch.setattr(main.settings, "runs_dir", tmp_path)
    async with _client() as c:
        csrf = await _login(c)
        empty = await c.post("/profile/import", data={"csrf": csrf, "github": ""})
        assert "upload%20a%20resume" in empty.headers["location"]
        bad_csrf = await c.post("/profile/import", data={"csrf": "nope"}, files={"resume": ("r.txt", b"x" * 50, "text/plain")})
        assert bad_csrf.status_code == 403
        assert (await c.get("/profile/import/../../etc")).status_code == 404
        assert (await c.get("/profile/import/" + "a" * 32)).status_code == 404
        # the 5 MB allowance is only for the upload route; other routes keep the 64 KB limit
        assert (await c.post("/jobs", data={"csrf": csrf, "job_url": "x" * 70_000})).status_code == 413
        assert (await c.post("/profile/import", data={"csrf": csrf}, files={"resume": ("r.pdf", b"x" * 6_000_000)})).status_code == 413
