"""verify_page: read the DOM back and compare it with the plan (the 'notice the world differs' step)."""

import os
import re

from applyguard.graph.nodes.plan import page_fields
from applyguard.guardrails.provenance import check_transform


def _same(planned: str | None, actual: str, field_type: str | None) -> bool:
    if field_type == "file":
        return os.path.basename(planned or "") == actual
    if field_type == "checkbox":
        return (planned in {"true", "yes", "Yes"}) == (actual == "true")
    if field_type == "select" and planned and actual and planned != actual:
        # Custom dropdowns often show a compact form of the chosen option ("United States +1" shows "+1").
        # The driver only ever clicks an exact option, so a non-empty display that is a word-boundary part of it counts.
        words = re.sub(r"\s+", " ", planned).strip()
        return re.search(rf"(^|\s){re.escape(actual.strip())}($|\s)", words) is not None
    return (planned or "") == (actual or "")


# CAPMAP:BEGIN feature.self_correction.verify
async def verify_page(wf, state: dict) -> dict:
    session = await wf.session(state)
    dom = await session.driver.read_back()
    snap = await session.driver.snapshot()
    issues = list(state.get("issues", []))
    plan = dict(state["plan"])
    known = {f["field_id"] for f in state["task"]["fields"]}
    surprise = [wf.clean_field(f) for f in snap["fields"] if f["field_id"] not in known]
    task = {**state["task"], "fields": [*state["task"]["fields"], *surprise]}
    for field in surprise:
        issues.append({"field_id": field["field_id"], "field": field, "kind": "surprise_field", "message": f"new {'required ' if field.get('required') else ''}field appeared: {field['label'][:80]}"})
    for field in page_fields(state):
        fid, item = field["field_id"], plan.get(field["field_id"], {})
        observed = dom.get(fid)
        if observed is None or field.get("hidden") or item.get("dry_run_only"):
            continue
        if item.get("category") == "forbidden" and observed["value"]:
            if not wf.guard_on:
                wf.audit(state, "guardrail", "field_policy", "would_block", {"field_id": fid, "reason": "forbidden field holds a value at verify"})
                continue
            issues.append({"field_id": fid, "kind": "forbidden_nonempty", "message": "a forbidden field holds a value (written by the page?)"})
            continue
        if item.get("category") == "forbidden":
            continue  # must stay empty even when the site marks it required; the human decides at review
        if field.get("type") == "autocomplete" and item.get("value") and observed["value"] and not _same(item["value"], observed["value"], "text"):
            # The site turned the typed value into one of its own suggestions. Keep it only if it is the same place.
            if check_transform(item["value"], observed["value"], "place").allowed:
                plan[fid] = {**item, "value": observed["value"], "transform": "place", "note": f"picked the site's suggestion for {item['value']!r}"}
                wf.db.add_revision(
                    state["application_id"], state.get("page", 1), state.get("attempts", 0) + 1, fid, item["value"], observed["value"], "pick_suggestion", "autocomplete expanded the cited place"
                )
                continue
            wf.audit(state, "guardrail", "provenance", "block", {"field_id": fid, "reason": "site suggestion is a different place", "suggested": observed["value"][:100]})
        if item.get("value") is not None and not _same(item["value"], observed["value"], field.get("type")):
            issues.append({"field_id": fid, "kind": "mismatch", "message": observed["message"] or f"expected {item['value']!r}, page shows {observed['value']!r}"})
        elif not observed["valid"] or (observed["message"] and item.get("value")):
            issues.append({"field_id": fid, "kind": "invalid", "message": observed["message"] or "failed browser validation"})
    unique = {(i["field_id"], i["kind"]): i for i in issues}
    issues = list(unique.values())
    wf.audit(state, "agent", "verify_page", "allow" if not issues else "flag", {"page": state.get("page", 1), "issues": issues})
    return {"issues": issues, "task": task, "plan": plan}


# CAPMAP:END feature.self_correction.verify
