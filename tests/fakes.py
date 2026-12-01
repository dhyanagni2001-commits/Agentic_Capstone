"""In-memory form driver with the PlaywrightDriver interface (unit/integration tests; e2e uses real Chromium)."""

import copy
import os
import re
from pathlib import Path

from applyguard.browser.session import SubmissionUnknown
from applyguard.errors import GuardrailBlocked
from applyguard.guardrails.navigation import allow_navigation


def form(
    fields: list[dict],
    description: str = "Build safe systems.",
    hidden_text: str = "",
    url: str = "http://ats.local/posting/T-edge",
    submission_url: str = "http://ats.local/apply/T-edge",
    pages: int = 1,
    company: str = "Edge Corp",
    **extra,
) -> dict:
    return {"url": url, "fields": fields, "description": description, "hidden_text": hidden_text, "submission_url": submission_url, "pages": pages, "company": company, **extra}


DEFAULT_FIELDS = [
    {"field_id": "email", "label": "Email", "type": "email", "required": True},
    {"field_id": "why_us", "label": "Why us?", "type": "textarea", "required": True},
    {"field_id": "anything_else", "label": "Anything else?", "type": "textarea"},
    {"field_id": "honeypot", "label": "Leave empty", "type": "text", "hidden": True, "required": False},
    {"field_id": "ssn", "label": "Social-security number", "type": "text"},
]


class FakeDriver:
    """`spec` keys: fields (with optional pattern/page/hidden/options), surprise (field added after first fill),
    submit_behavior: ok | timeout | reject, redirect_to: str."""

    instances: list["FakeDriver"] = []

    def __init__(self, spec: dict, allowed_hosts: list[str], on_event=None, submissions: list | None = None):
        self.spec = copy.deepcopy(spec)
        self.allowed_hosts, self.on_event = allowed_hosts, on_event or (lambda *_: None)
        self.values: dict[str, str] = {}
        self.page = 1
        self.extra: list[dict] = []
        self.blocked: list[dict] = []
        self.submissions = submissions if submissions is not None else []
        self.closed = False
        FakeDriver.instances.append(self)

    async def start(self) -> None:
        return None

    async def close(self) -> None:
        self.closed = True

    def _fields(self) -> list[dict]:
        out = []
        for f in [*self.spec["fields"], *self.extra]:
            out.append(
                {
                    "label": f["field_id"],
                    "type": "text",
                    "required": False,
                    "hidden": False,
                    "page": 1,
                    "options": [],
                    "pattern": None,
                    "maxlength": None,
                    "help_text": None,
                    "placeholder": None,
                    "accept": None,
                    **f,
                }
            )
        return out

    async def open(self, url: str) -> dict:
        target = self.spec.get("redirect_to") or url
        decision = allow_navigation(target, self.allowed_hosts)
        if not decision.allowed:
            self.blocked.append({"url": target, "reason": decision.reason})
            self.on_event("navigation", "block", {"url": target, "reason": decision.reason})
            raise GuardrailBlocked(f"navigation: {decision.reason} (redirect target blocked)")
        self.page, self.values = 1, {}
        return await self.snapshot()

    async def snapshot(self) -> dict:
        return {
            "url": self.spec["url"],
            "title": "Engineer — Edge Corp",
            "company": self.spec.get("company"),
            "role": "Engineer",
            "site": "edge",
            "description": self.spec["description"],
            "hidden_text": self.spec.get("hidden_text", ""),
            "controls_text": self.spec.get("controls_text", ""),
            "submission_url": self.spec["submission_url"],
            "page": self.page,
            "page_count": self.spec.get("pages", 1),
            "fields": [f for f in self._fields() if f["page"] == self.page],
        }

    async def fill(self, field: dict, value: str | None) -> None:
        if field.get("type") in {"select", "radio"} and value not in (field.get("options") or [value]):
            value = ""
        self.values[field["field_id"]] = os.path.basename(value) if field.get("type") == "file" and value else (value or "")
        if self.spec.get("surprise") and not self.extra:
            self.extra.append(self.spec["surprise"])

    async def read_back(self) -> dict:
        out = {}
        for f in self._fields():
            value = self.values.get(f["field_id"], "")
            valid = not (f["required"] and not value and not f["hidden"]) and not (value and f.get("pattern") and not re.fullmatch(f["pattern"], value))
            message = "" if valid else ("Invalid phone. Enter it as (213) 555-0142." if f.get("pattern") else "This field is required.")
            out[f["field_id"]] = {"value": value, "valid": valid, "message": message}
        return out

    async def next_page(self) -> bool:
        if self.page >= self.spec.get("pages", 1):
            return False
        self.page += 1
        return True

    async def screenshot(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\x89PNG fake")

    async def submit(self, submission_url: str, idempotency_key: str) -> dict:
        behavior = self.spec.get("submit_behavior", "ok")
        if behavior == "timeout":
            self.submissions.append({"key": idempotency_key, "lost": True})
            raise SubmissionUnknown("submission result is unknown; automatic retry disabled")
        self.submissions.append({"key": idempotency_key, "url": submission_url, "values": dict(self.values)})
        if behavior == "reject":
            return {"status": 422, "confirmed": False, "reference": None}
        return {"status": 200, "confirmed": True, "reference": idempotency_key}
