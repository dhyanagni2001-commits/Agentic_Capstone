"""ask_human / escalate: LangGraph interrupt() surfaced on the web question page; resumed by Command(resume=...)."""

from typing import Any

from langgraph.types import interrupt


# CAPMAP:BEGIN feature.hitl_interrupt
async def ask_human(wf, state: dict) -> dict:
    questions, kind = state.get("questions", []), state.get("question_kind", "question")
    # Mark required questions so an empty answer is refused at input time instead of looping through verify.
    questions = [{**q, "required": bool((state["plan"].get(q["field_id"]) or {}).get("required", q.get("required", False)))} for q in questions]
    wf.db.update_application(state["application_id"], status="needs_input", questions_json=wf.dumps({"kind": kind, "questions": questions}))
    wf.audit(state, "agent", kind, "pause", {"fields": [q["field_id"] for q in questions]})
    answers = interrupt({"kind": kind, "questions": questions})  # pauses the graph; state is checkpointed
    plan = dict(state["plan"])
    for question in questions:
        value = (answers or {}).get(question["field_id"])
        if value is None or not str(value).strip():
            continue
        item = dict(plan.get(question["field_id"]) or {})
        item.update(value=str(value), source="human", source_ids=[f"human:{state['application_id']}"], confidence=1.0, transform="none", note=f"answered by human ({kind})")
        plan[question["field_id"]] = item
    wf.db.update_application(state["application_id"], status="running", questions_json=None)
    wf.audit(state, "human", kind, "allow", {"answered": sorted(k for k, v in (answers or {}).items() if str(v).strip())})
    return {"plan": plan, "questions": [], "attempts": 0 if kind == "escalation" else state.get("attempts", 0)}


async def escalate(wf, state: dict) -> dict:
    """Revision cap reached: hand the failing fields to the human with the site's error messages."""
    from applyguard.guardrails.field_policy import classify_field

    questions, plan = [], dict(state["plan"])
    for issue in state.get("issues", []):
        field: dict[str, Any] = issue.get("field") or next((f for f in state["task"]["fields"] if f["field_id"] == issue["field_id"]), {})
        if issue["field_id"] not in plan and field:  # a field that appeared after planning (no replan ran)
            category = classify_field(field["field_id"], field.get("label", ""), field.get("type", "text"), field.get("help_text"))
            plan[issue["field_id"]] = {
                "label": field.get("label", issue["field_id"]),
                "type": field.get("type", "text"),
                "page": field.get("page", state.get("page", 1)),
                "required": field.get("required", False),
                "category": category,
                "value": None,
                "source": "none",
                "source_ids": [],
                "confidence": 0.0,
                "transform": "none",
                "hidden": False,
                "note": "appeared after planning",
            }
        item = plan.get(issue["field_id"], {})
        if item.get("category") == "forbidden":
            continue
        questions.append(
            {
                "field_id": issue["field_id"],
                "label": item.get("label") or field.get("label", issue["field_id"]),
                "type": field.get("type"),
                "options": field.get("options", []),
                "reason": f"{issue['kind']}: {issue.get('message') or 'value rejected'}",
                "suggested": item.get("value") or "",
            }
        )
    if not questions:
        from applyguard.errors import GuardrailBlocked

        raise GuardrailBlocked("verify: the page keeps writing a forbidden field after the revision cap")
    wf.audit(state, "agent", "escalate", "pause", {"attempts": state.get("attempts", 0), "issues": state.get("issues", [])})
    return {"plan": plan, "questions": questions, "question_kind": "escalation", "issues": []}


# CAPMAP:END feature.hitl_interrupt
