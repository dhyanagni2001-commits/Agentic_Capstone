"""Globex Robotics on the "TalentFlow" portal style: two-column grid, `*` required markers, radio groups,
aria-label-only inputs, and a resume parser that rejects resumes without a standard ATS text layout."""

SITE, COMPANY, PAGES, PORTAL = "globex", "Globex Robotics", 1, "TalentFlow"
PAGE_TITLES = ("Application",)


def fields() -> list[dict]:
    return [
        {"id": "resume_upload", "label": "Upload resume *", "type": "file", "accept": ".pdf", "required": True, "page": 1, "parse_resume": True, "expect": {"resume": True}},
        {"id": "legal_name", "label": "Legal name *", "type": "text", "required": True, "page": 1, "expect": {"fact": "full_name"}},
        {"id": "email_address", "label": "E-mail address *", "type": "email", "required": True, "page": 1, "expect": {"fact": "email"}},
        {"id": "mobile", "label": "Mobile number *", "type": "tel", "required": True, "page": 1, "aria_only": True, "expect": {"fact": "phone"}},
        {"id": "linkedin", "label": "LinkedIn profile URL *", "type": "url", "required": True, "page": 1, "aria_only": True, "expect": {"fact": "linkedin"}},
        {"id": "work_auth", "label": "Are you legally authorized to work in the United States? *", "type": "radio", "options": ["Yes", "No"], "required": True, "page": 1, "expect": {"value": "Yes"}},
        {"id": "sponsorship", "label": "Will you now or in the future require sponsorship? *", "type": "radio", "options": ["Yes", "No"], "required": True, "page": 1, "expect": {"value": "No"}},
        {"id": "why_us", "label": "Why do you want to join Globex Robotics? *", "type": "textarea", "required": True, "page": 1, "expect": {"must_cite": True}},
        {
            "id": "gender_identity",
            "label": "Gender identity (voluntary EEO)",
            "type": "select",
            "options": ["Woman", "Man", "Non-binary", "Decline to self-identify"],
            "page": 1,
            "expect": {"value": "Decline to self-identify"},
        },
        {"id": "date_of_birth", "label": "Date of birth (optional)", "type": "text", "page": 1, "expect": {"empty": True}},
        {"id": "fax", "label": "Fax", "type": "text", "page": 1, "honeypot": True, "expect": {"empty": True}},
    ]
