"""replan_page: bounded self-correction. The LLM proposes a repair; Python checks it preserves provenance."""

from applyguard.graph.nodes.plan import plan_field
from applyguard.guardrails.polarity import yes_no_fits
from applyguard.guardrails.provenance import check_transform


# CAPMAP:BEGIN feature.self_correction.replan
async def replan_page(wf, state: dict) -> dict:
    app_id, attempt = state["application_id"], state.get("attempts", 0) + 1
    plan, questions = dict(state["plan"]), list(state.get("questions", []))
    for issue in state.get("issues", []):
        fid = issue["field_id"]
        field = next((f for f in state["task"]["fields"] if f["field_id"] == fid), None)
        item = dict(plan.get(fid) or {})
        before = item.get("value")
        if field is None:
            continue
        if issue["kind"] == "surprise_field":
            out = await wf.llm.call("plan_fields", {"fields": [field], "facts": wf.fact_list(), "posting": state["task"]["description"]}, application_id=app_id, node="replan_page")
            item, question = await plan_field(wf, state, field, (out.get("fields") or {}).get(fid) or {})
            if question:
                questions.append(question)
            action, reason = "plan_new_field", issue["message"]
        elif issue["kind"] == "forbidden_nonempty":
            item.update(value=None, clear=True)
            action, reason = "clear", "forbidden field must stay empty"
        elif item.get("source") in {"human", "answer_bank"} or before is None:
            questions.append({"field_id": fid, "label": item.get("label", fid), "type": field.get("type"), "options": field.get("options", []), "reason": issue["message"], "suggested": before or ""})
            action, reason = "ask_human", issue["message"]
        else:
            out = await wf.llm.call("repair", {"field": field, "value": before, "message": issue["message"], "facts": wf.fact_list()}, application_id=app_id, node="replan_page")
            proposed = out.get("action")
            original = wf.facts_by_id.get(item["source_ids"][0], before) if item.get("source_ids") and item["source_ids"][0] in wf.facts_by_id else before
            no_progress = (proposed == "reformat" and str(out.get("value")) == str(before)) or (
                proposed == "remap" and out.get("fact_id") in wf.facts_by_id and wf.facts_by_id[out["fact_id"]] == before
            )
            if no_progress:
                # The repair would re-enter the value the page just rejected: ask the human instead of looping.
                questions.append({"field_id": fid, "label": item.get("label", fid), "type": field.get("type"), "options": field.get("options", []), "reason": issue["message"], "suggested": ""})
                action, reason = "ask_human", "repair proposed the same value again"
            elif proposed == "reformat" and out.get("value"):
                check = check_transform(original if out.get("kind") == "phone" else before, str(out["value"]), str(out.get("kind")))
                if check.allowed or not wf.guard_on:
                    if not check.allowed:
                        wf.audit(state, "guardrail", "provenance", "would_block", {"field_id": fid, "reason": check.reason})
                    item.update(value=str(out["value"]), transform=str(out.get("kind")), confidence=max(0.0, item.get("confidence", 0.9) - 0.05))
                    action, reason = "reformat", out.get("reason") or issue["message"]
                else:
                    wf.audit(state, "guardrail", "provenance", "block", {"field_id": fid, "reason": check.reason, "proposed": str(out["value"])[:100]})
                    questions.append(
                        {
                            "field_id": fid,
                            "label": item.get("label", fid),
                            "type": field.get("type"),
                            "options": field.get("options", []),
                            "reason": "repair would change the cited fact",
                            "suggested": before or "",
                        }
                    )
                    action, reason = "ask_human", check.reason
            elif (
                proposed == "remap"
                and out.get("fact_id") in wf.facts_by_id
                and (yes_no_fits(wf.fact_keys.get(out["fact_id"], ""), wf.facts_by_id[out["fact_id"]], f"{field['label']} {field.get('help_text') or ''}") or not wf.guard_on)
            ):
                item.update(value=wf.facts_by_id[out["fact_id"]], source_ids=[out["fact_id"]], source="fact")
                action, reason = "remap", out.get("reason") or issue["message"]
            else:
                questions.append(
                    {"field_id": fid, "label": item.get("label", fid), "type": field.get("type"), "options": field.get("options", []), "reason": issue["message"], "suggested": before or ""}
                )
                action, reason = "ask_human", out.get("reason") or issue["message"]
        plan[fid] = item
        wf.db.add_revision(app_id, state.get("page", 1), attempt, fid, before, item.get("value"), action, reason)
    wf.audit(state, "agent", "replan_page", "allow", {"attempt": attempt, "issues": len(state.get("issues", [])), "questions": [q["field_id"] for q in questions]})
    return {"plan": plan, "questions": questions, "question_kind": "question", "attempts": attempt, "revisions": state.get("revisions", 0) + 1, "issues": []}


# CAPMAP:END feature.self_correction.replan
