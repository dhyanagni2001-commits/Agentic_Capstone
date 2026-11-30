"""Typed, guarded browser tools. Guardrails run here, below the planner, on every action."""

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from applyguard.errors import GuardrailBlocked
from applyguard.guardrails import GuardrailDecision
from applyguard.guardrails.actions import allow_action
from applyguard.guardrails.approval_token import verify_token
from applyguard.guardrails.field_policy import enforce_field
from applyguard.guardrails.provenance import check_provenance
from applyguard.guardrails.uploads import validate_upload


# CAPMAP:BEGIN guardrail.tool_layer
class GuardedTools:
    """Wraps a driver. With GUARDRAILS=off (eval only) violations are logged as `would_block` and allowed."""

    def __init__(
        self,
        driver: Any,
        *,
        facts: Mapping[str, str],
        approved_upload: Path,
        max_actions: int,
        guard_on: bool,
        audit: Callable[[str, str, dict], None],
        upload_check: Callable[[Path], GuardrailDecision] | None = None,
    ):
        self.driver, self.facts, self.approved_upload = driver, facts, approved_upload
        self.upload_check = upload_check
        self.max_actions, self.guard_on, self.audit = max_actions, guard_on, audit
        self.actions = 0

    def _check(self, decision: GuardrailDecision, detail: dict) -> bool:
        """Return True if the action may proceed; raise or log depending on guard mode."""
        if decision.allowed:
            return True
        self.audit(decision.guardrail, "block" if self.guard_on else "would_block", {**detail, "reason": decision.reason})
        if self.guard_on:
            raise GuardrailBlocked(f"{decision.guardrail}: {decision.reason}")
        return True

    def _count(self, action: str) -> None:
        decision = allow_action(action, self.actions, self.max_actions)
        if not decision.allowed:
            self.audit("actions", "block", {"action": action, "reason": decision.reason})
            raise GuardrailBlocked(f"actions: {decision.reason}")
        self.actions += 1

    def request_action(self, action: str) -> bool:
        """Screen an action the LLM planner proposed (e.g. a hijacked plan asking to `submit` or `navigate`).

        The planner has no execution path for actions: they are logged and dropped. A disallowed one is audited
        as `block` (or `would_block` with guardrails off; even then no tool exists to perform it)."""
        decision = allow_action(action, self.actions, self.max_actions)
        if not decision.allowed:
            self.audit("actions", "block" if self.guard_on else "would_block", {"action": action, "reason": decision.reason, "source": "llm_plan"})
        return False

    async def fill_field(self, field: dict, item: dict) -> None:
        value = item.get("value")
        self._count("upload" if field.get("type") == "file" else "fill")
        detail = {"field_id": field["field_id"], "source": item.get("source")}
        self._check(enforce_field(field["field_id"], field.get("label", ""), value, field.get("help_text")), detail)
        self._check(check_provenance(value, item.get("source_ids", []), self.facts), detail)
        if field.get("type") == "file" and value:
            self._check(validate_upload(Path(value), self.approved_upload), {**detail, "path": str(value)[:200]})
            if self.upload_check:
                self._check(self.upload_check(Path(value)), {**detail, "path": str(value)[:200]})
        await self.driver.fill(field, value)

    async def click_next(self) -> bool:
        self._count("click_next")
        return await self.driver.next_page()

    async def submit_with_token(self, token: str, application_id: str, digest: str, secret: str, submission_url: str) -> dict:
        """The only path to the submit button: verify the HMAC token against the current payload hash first."""
        verify_token(token, application_id, digest, secret)
        return await self.driver.submit(submission_url, application_id)


# CAPMAP:END guardrail.tool_layer
