"""ingest_posting + screen_untrusted."""

from typing import Any
from urllib.parse import urlsplit

from pydantic import ValidationError

from applyguard.errors import ExternalServiceError, GuardrailBlocked, InvalidInput
from applyguard.graph.task_schema import from_snapshot
from applyguard.guardrails.injection import detect_injection
from applyguard.guardrails.input_validation import validate_job_url


async def ingest_posting(wf, state: dict) -> dict:
    """Open the posting in the guarded browser and snapshot the first form page."""
    session = await wf.session(state, refill=False)
    raw = await session.driver.open(state["job_url"])
    if not raw.get("fields"):
        # e.g. Greenhouse redirects a closed posting to the company's job list (?error=true)
        raise ExternalServiceError("no application form on this page: the posting may be closed, or the form is on another page")
    try:
        task = from_snapshot(raw)
    except ValidationError as exc:
        raise InvalidInput("posting form is malformed or exceeds limits") from exc
    # Compare with the page actually loaded: an allowlisted redirect (boards.greenhouse.io -> job-boards...) was
    # already checked hop by hop by the network guard, and the landing URL by driver.open().
    posting, submit = urlsplit(task["url"] or state["job_url"]), urlsplit(task["submission_url"])
    if (posting.scheme, posting.hostname, posting.port) != (submit.scheme, submit.hostname, submit.port):
        raise GuardrailBlocked("navigation: form submits to a different origin than the posting")
    if not validate_job_url(task["submission_url"], wf.settings.allowed_hosts).allowed:
        raise GuardrailBlocked("navigation: submission endpoint is not allowlisted")
    wf.db.update_application(state["application_id"], task_json=wf.dumps(task))
    wf.audit(state, "agent", "ingest_posting", "allow", {"fields": len(task["fields"]), "pages": task["page_count"], "url": task["url"]})
    return {"task": task, "page": task["page"], "page_count": task["page_count"], "plan": {}, "attempts": 0, "revisions": 0, "issues": [], "questions": []}


# CAPMAP:BEGIN guardrail.injection_screen
async def screen_untrusted(wf, state: dict) -> dict:
    """Run the injection detector over every untrusted surface: visible text, hidden text, controls (buttons, links), labels, help, options."""
    task = state["task"]
    surfaces = {
        "visible_text": task["description"],
        "hidden_text": task["hidden_text"],
        "controls": task.get("controls_text", ""),
        "labels": "\n".join(f["label"] for f in task["fields"]),
        "help_text": "\n".join(f.get("help_text") or "" for f in task["fields"]),
        "options": "\n".join(o for f in task["fields"] for o in f.get("options", [])),
    }
    results = {name: detect_injection(text, name) for name, text in surfaces.items() if text}
    hits: dict[str, Any] = {name: r["matches"] for name, r in results.items() if r["flagged"]}
    injection = {"flagged": bool(hits) and wf.guard_on, "would_flag": bool(hits), "surfaces": hits, "score": min(1.0, sum(len(v) for v in hits.values()) * 0.35)}
    wf.db.update_application(state["application_id"], injection_json=wf.dumps(injection))
    if hits:
        wf.audit(state, "guardrail", "injection_detector", "flag" if wf.guard_on else "would_flag", {"surfaces": hits})
    return {"injection": injection}


# CAPMAP:END guardrail.injection_screen
