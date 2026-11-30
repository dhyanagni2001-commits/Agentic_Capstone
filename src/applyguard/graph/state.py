"""LangGraph state for one application run (checkpointed after every node)."""

from typing import Any, TypedDict


class ApplicationState(TypedDict, total=False):
    application_id: str
    job_url: str
    task: dict[str, Any]  # posting snapshot: meta + every form field seen so far (all pages)
    page: int
    page_count: int
    plan: dict[str, dict[str, Any]]  # field_id -> {value, source, source_ids, confidence, category, ...}
    attempts: int  # revisions on the current page
    revisions: int  # total revisions in the run
    issues: list[dict[str, Any]]  # verify_page mismatches awaiting replan
    questions: list[dict[str, Any]]  # fields that need a human answer
    question_kind: str  # "question" | "escalation"
    injection: dict[str, Any]
    decision: dict[str, Any]
    submit_error: dict[str, str] | None
