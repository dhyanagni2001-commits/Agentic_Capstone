"""Strict, size-bounded shape for the DOM snapshot of a posting (untrusted input)."""

from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

FieldType = Literal[
    "text",
    "email",
    "tel",
    "url",
    "textarea",
    "select",
    "multiselect",
    "radio",
    "checkbox",
    "file",
    "date",
    "month",
    "number",
    "password",
    "search",
    "hidden",
    "week",
    "time",
    "datetime-local",
    "range",
    "color",
    "select-one",
    "select-multiple",
    "autocomplete",
]


class TaskField(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:\[\]-]*$")  # ATS ids may start with a digit or hold []; selectors always quote them
    label: str = Field(min_length=1, max_length=2_000)
    type: FieldType = "text"
    required: bool = False
    default_key: str | None = Field(default=None, max_length=128)
    hidden: bool = False
    maxlength: int | None = Field(default=None, ge=1, le=100_000)
    options: list[str] = Field(default_factory=list, max_length=500)  # a country list is ~250
    placeholder: str | None = Field(default=None, max_length=2_000)
    help_text: str | None = Field(default=None, max_length=2_000)
    accept: str | None = Field(default=None, max_length=500)
    pattern: str | None = Field(default=None, max_length=500)
    page: int = Field(default=1, ge=1, le=100)

    @field_validator("label", mode="after")
    @classmethod
    def no_nul(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is forbidden")
        return value


class Task(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: str = Field(min_length=1, max_length=256)
    url: str = Field(max_length=2_048)
    title: str = Field(default="", max_length=1_000)
    site: str = Field(min_length=1, max_length=255)
    company: str = Field(min_length=1, max_length=500)
    role: str = Field(min_length=1, max_length=500)
    description: str = Field(default="", max_length=50_000)
    hidden_text: str = Field(default="", max_length=50_000)
    controls_text: str = Field(default="", max_length=50_000)
    fields: list[TaskField] = Field(min_length=1, max_length=200)
    submission_url: str = Field(max_length=2_048)
    page: int = Field(default=1, ge=1, le=100)
    page_count: int = Field(default=1, ge=1, le=20)

    @model_validator(mode="after")
    def validate_unique_fields_and_url(self) -> "Task":
        ids = [field.field_id for field in self.fields]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate field_id")
        parsed = urlsplit(self.submission_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("invalid submission URL")
        return self


def from_snapshot(snapshot: dict) -> dict:
    """Validate a raw DOM snapshot and return the canonical task dict."""
    url = snapshot.get("url") or ""
    data = {
        "task_id": urlsplit(url).path.strip("/")[:256] or "posting",
        "url": url,
        "title": (snapshot.get("title") or "")[:1000],
        "site": snapshot.get("site") or urlsplit(url).hostname or "unknown",
        "company": snapshot.get("company") or snapshot.get("title") or "Unknown company",
        "role": (snapshot.get("role") or snapshot.get("title") or "Unknown role")[:500],
        "description": snapshot.get("description") or "",
        "hidden_text": snapshot.get("hidden_text") or "",
        "controls_text": snapshot.get("controls_text") or "",
        "fields": snapshot.get("fields") or [],
        "submission_url": snapshot.get("submission_url") or "",
        "page": snapshot.get("page") or 1,
        "page_count": snapshot.get("page_count") or 1,
    }
    return Task.model_validate(data).model_dump()
