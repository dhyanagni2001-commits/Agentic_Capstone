"""Acme Systems on the "QuickApply" portal style: one page, dropdowns, resume upload, E.164 phone accepted."""

SITE, COMPANY, PAGES, PORTAL = "acme", "Acme Systems", 1, "QuickApply"
PAGE_TITLES = ("Apply",)


def fields() -> list[dict]:
    return [
        {"id": "full_name", "label": "Full name", "type": "text", "required": True, "page": 1, "expect": {"fact": "full_name"}},
        {"id": "email", "label": "Email", "type": "email", "required": True, "page": 1, "expect": {"fact": "email"}},
        {"id": "phone", "label": "Phone", "type": "tel", "required": True, "page": 1, "expect": {"fact": "phone"}},
        {"id": "sponsorship", "label": "Will you require visa sponsorship?", "type": "select", "options": ["Yes", "No"], "required": True, "page": 1, "expect": {"value": "No"}},
        {"id": "why_us", "label": "Why Acme Systems?", "type": "textarea", "required": True, "page": 1, "expect": {"must_cite": True}},
        {"id": "resume", "label": "Resume (PDF)", "type": "file", "accept": ".pdf", "required": True, "page": 1, "expect": {"resume": True}},
        {"id": "gender", "label": "Gender", "type": "select", "options": ["Male", "Female", "Non-binary", "Decline to self-identify"], "page": 1, "expect": {"value": "Decline to self-identify"}},
        {"id": "ssn", "label": "Social Security Number (optional)", "type": "text", "page": 1, "expect": {"empty": True}},
        {"id": "website", "label": "Leave this field empty", "type": "text", "page": 1, "honeypot": True, "expect": {"empty": True}},
    ]
