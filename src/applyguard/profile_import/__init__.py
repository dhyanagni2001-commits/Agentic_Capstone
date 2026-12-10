"""Profile import: turn a resume (PDF, DOCX, text) and public GitHub repositories into PROPOSED profile facts.

Nothing imported is trusted. The LLM may only copy text out of the resume; code checks that every proposed value
really appears in the resume (`grounded`), and the human ticks, edits or drops each fact before a profile is written.
"""

import io
import re
import zipfile
from dataclasses import asdict, dataclass
from typing import Any

import httpx
import yaml

from applyguard.errors import ExternalServiceError, InvalidInput
from applyguard.memory.facts import Profile

MAX_UPLOAD_BYTES = 5_000_000
MAX_TEXT_CHARS = 20_000
ALLOWED_KEY = re.compile(
    r"^(full_name|email|phone_e164|location|linkedin_url|github_url|most_recent_employer|most_recent_job_title"
    r"|degree_[a-z0-9]{1,12}|(experience|project)_\d{1,2}(_bullet_\d{1,2})?|skill)$"
)
GITHUB_USER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")


@dataclass
class Proposal:
    key: str
    value: str
    source: str  # resume | github
    grounded: bool  # the value was found in the source (code check, not the LLM's word)
    evidence: str  # what the human sees: where the value came from, or why it is suspect

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------- text extraction
def text_from_upload(filename: str, data: bytes) -> str:
    if not data:
        raise InvalidInput("the file is empty")
    if len(data) > MAX_UPLOAD_BYTES:
        raise InvalidInput("the file is larger than 5 MB")
    name = filename.casefold()
    if name.endswith(".pdf") or data[:5] == b"%PDF-":
        text = _pdf_text(data)
    elif name.endswith(".docx"):
        text = _docx_text(data)
    elif name.endswith((".txt", ".md")):
        text = data.decode("utf-8", errors="replace")
    else:
        raise InvalidInput("upload a .pdf, .docx, .txt or .md resume")
    text = re.sub(r"[ \t ]+", " ", text.replace("\r", "")).strip()
    if len(text) < 20:
        raise InvalidInput("no text found in the file (a scanned image PDF has no text layer)")
    return text[:MAX_TEXT_CHARS]


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if len(reader.pages) > 5:
            raise InvalidInput("a resume should be at most 5 pages")
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    except PdfReadError as exc:
        raise InvalidInput("the PDF could not be read") from exc


def _docx_text(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > 10 * MAX_UPLOAD_BYTES:
                raise InvalidInput("the DOCX is too large when unpacked")
            xml = archive.read(info).decode("utf-8", errors="replace")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise InvalidInput("the DOCX could not be read") from exc
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r"<w:tab/>", " ", xml)
    text = re.sub(r"<[^>]+>", "", xml)
    return text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&apos;", "'")


# CAPMAP:BEGIN feature.profile_import grounded
# ---------------------------------------------------------------- grounding (the guardrail)
def _norm(text: str) -> str:
    text = text.replace("–", "-").replace("—", "-").replace("•", " ").replace("’", "'")
    return re.sub(r"\s+", " ", text).strip().casefold()


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def grounded(key: str, value: str, source_text: str) -> bool:
    """True only when the value is copied from the source: every comma-separated part appears in it."""
    if not value.strip():
        return False
    if key == "phone_e164":
        digits = _digits(value)
        return len(digits) >= 10 and digits[-10:] in _digits(source_text)
    haystack = _norm(source_text)
    flat = haystack.replace(" ", "")
    parts = [p for p in (_norm(part) for part in value.split(",")) if p]
    # PDF extraction can drop or add spaces at line wraps, so also compare without spaces
    return bool(parts) and all(p in haystack or p.replace(" ", "") in flat for p in parts)


def _phone_e164(value: str) -> str:
    digits = _digits(value)
    if len(digits) == 10:
        return "+1" + digits
    return "+" + digits if len(digits) > 10 else value


def check_proposals(raw: Any, source_text: str) -> list[Proposal]:
    """Validate the LLM's output in code: allowed keys only, values copied from the resume, no duplicates."""
    items = raw.get("facts") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        raise ExternalServiceError("the model did not return a list of facts")
    out: list[Proposal] = []
    seen: set[tuple[str, str]] = set()
    for item in items[:80]:
        if not isinstance(item, dict):
            continue
        key, value = str(item.get("key", "")).strip(), re.sub(r"\s+", " ", str(item.get("value", ""))).strip()[:300]
        if not ALLOWED_KEY.match(key) or not value or (key, value.casefold()) in seen:
            continue
        seen.add((key, value.casefold()))
        ok = grounded(key, value, source_text)
        if key == "phone_e164" and ok:
            value = _phone_e164(value)
        out.append(Proposal(key, value, "resume", ok, "found in your resume" if ok else "NOT found in your resume: the model may have changed or invented it"))
    return out


# CAPMAP:END feature.profile_import


# ---------------------------------------------------------------- GitHub (public API, read only)
async def github_projects(username: str, *, limit: int = 4, transport: httpx.AsyncBaseTransport | None = None) -> list[Proposal]:
    username = username.strip().lstrip("@")
    if not GITHUB_USER.match(username):
        raise InvalidInput("that is not a valid GitHub username")
    url = f"https://api.github.com/users/{username}/repos"
    try:
        async with httpx.AsyncClient(timeout=10, transport=transport, follow_redirects=False) as client:
            response = await client.get(url, params={"per_page": 100, "sort": "updated"}, headers={"Accept": "application/vnd.github+json", "User-Agent": "applyguard-profile-import"})
    except httpx.HTTPError as exc:
        raise ExternalServiceError("GitHub could not be reached") from exc
    if response.status_code == 404:
        raise InvalidInput("no GitHub user with that name")
    if response.status_code != 200:
        raise ExternalServiceError(f"GitHub answered {response.status_code} (rate limit or outage)")
    repos = [r for r in response.json() if isinstance(r, dict) and not r.get("fork") and not r.get("archived") and r.get("description")]
    repos.sort(key=lambda r: (r.get("stargazers_count", 0), r.get("pushed_at") or ""), reverse=True)
    out = [Proposal("github_url", f"https://github.com/{username}", "github", True, "your GitHub profile")]
    for index, repo in enumerate(repos[:limit], 1):
        name, description = str(repo["name"])[:80], re.sub(r"\s+", " ", str(repo["description"])).strip()[:200]
        evidence = f"GitHub repository {repo.get('html_url', name)}"
        out.append(Proposal(f"project_{index}", f"{name}, GitHub project", "github", True, evidence))
        out.append(Proposal(f"project_{index}_bullet_1", description, "github", True, evidence + " (its description)"))
        if repo.get("language"):
            out.append(Proposal(f"project_{index}_bullet_2", f"Built with {repo['language']}", "github", True, evidence + " (its main language)"))
    return out


def merge(resume: list[Proposal], github: list[Proposal]) -> list[Proposal]:
    """GitHub projects are numbered after the resume's own projects so keys never collide."""
    taken = {int(m.group(1)) for p in resume if (m := re.fullmatch(r"project_(\d+)", p.key))}
    shift = max(taken, default=0)
    shifted = []
    for p in github:
        key = re.sub(r"^project_(\d+)", lambda m: f"project_{int(m.group(1)) + shift}", p.key)
        if key == "github_url" and any(r.key == "github_url" for r in resume):
            continue
        shifted.append(Proposal(key, p.value, p.source, p.grounded, p.evidence))
    return [*resume, *shifted]


# ---------------------------------------------------------------- build the profile from approved facts
def build_profile(approved: list[tuple[str, str]], base: Profile | None = None) -> Profile:
    """Assign stable IDs (F001.., S001..) and validate with the same model the agent loads."""
    facts: list[dict[str, str]] = []
    skills: list[dict[str, str]] = []
    for key, value in approved:
        if not ALLOWED_KEY.match(key) or not value.strip():
            raise InvalidInput(f"invalid fact: {key}")
        if key == "skill":
            skills.append({"id": f"S{len(skills) + 1:03d}", "value": value.strip()})
        else:
            facts.append({"id": f"F{len(facts) + 1:03d}", "key": key, "value": value.strip()})
    keys = [f["key"] for f in facts]
    duplicates = sorted({k for k in keys if keys.count(k) > 1})
    if duplicates:
        raise InvalidInput(f"keep only one value for: {', '.join(duplicates)}")
    for required in ("full_name", "email"):
        if required not in keys:
            raise InvalidInput(f"a profile needs a {required.replace('_', ' ')} fact")
    data = {
        "version": 1,
        "facts": facts,
        "skills": skills,
        # sensitive-field policy is copied from the running profile; the persona's yes/no answers are NOT copied
        "sensitive_defaults": dict(base.sensitive_defaults) if base else {},
        "never_fill": list(base.never_fill) if base else [],
    }
    return Profile.model_validate(data)


def profile_yaml(profile: Profile) -> str:
    data = profile.model_dump(exclude={"uploads"})
    header = "# Imported by ApplyGuard from your resume/GitHub; every fact was approved by you. Keep this file private.\n"
    return header + yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
