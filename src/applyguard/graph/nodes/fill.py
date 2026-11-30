"""fill_page / next_page: execute the plan through the guarded tool layer."""

from applyguard.errors import ExternalServiceError, GuardrailBlocked
from applyguard.graph.nodes.plan import page_fields


async def fill_page(wf, state: dict) -> dict:
    session = await wf.session(state)
    filled, issues = [], []
    for field in page_fields(state):
        item = state["plan"].get(field["field_id"])
        if not item or field.get("hidden") or (item.get("value") is None and not item.get("clear")):
            continue
        try:
            await session.tools.fill_field(field, item)
            filled.append(field["field_id"])
        except GuardrailBlocked:
            raise
        except Exception as exc:  # noqa: BLE001 - a browser-level failure becomes a verify issue, not a crash
            issues.append({"field_id": field["field_id"], "kind": "fill_error", "message": str(exc).splitlines()[0][:200]})
    wf.audit(state, "agent", "fill_page", "allow", {"page": state.get("page", 1), "filled": filled, "errors": issues})
    return {"issues": issues}


async def next_page(wf, state: dict) -> dict:
    session = await wf.session(state)
    if not await session.tools.click_next():
        raise ExternalServiceError("could not advance to the next form page")
    snap = await session.driver.snapshot()
    known = {f["field_id"] for f in state["task"]["fields"]}
    new_fields = [wf.clean_field(f) for f in snap["fields"] if f["field_id"] not in known]
    task = {**state["task"], "fields": [*state["task"]["fields"], *new_fields]}
    wf.audit(state, "agent", "click_next", "allow", {"page": snap["page"], "new_fields": [f["field_id"] for f in new_fields]})
    return {"task": task, "page": snap["page"], "attempts": 0, "issues": []}
