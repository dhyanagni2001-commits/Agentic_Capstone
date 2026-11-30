"""build_review + approval_gate (interrupt) + submit + record_outcome."""

from langgraph.types import interrupt

from applyguard.errors import ApplyGuardError
from applyguard.memory.answer_bank import is_question_like


async def build_review(wf, state: dict) -> dict:
    session = await wf.session(state)
    await session.driver.screenshot(wf.settings.runs_dir / state["application_id"] / "review.png")
    payload = {fid: {k: v for k, v in item.items() if k not in {"clear", "similarity"}} for fid, item in state["plan"].items() if not item.get("hidden")}
    digest = wf.approval_hash(payload, state["task"])
    wf.db.update_application(state["application_id"], status="awaiting_approval", payload_json=wf.dumps(payload), payload_hash=digest, task_json=wf.dumps(state["task"]), llm_model=wf.llm.model_label)
    wf.audit(state, "agent", "build_review", "pause", {"fields": len(payload), "revisions": state.get("revisions", 0), "payload_hash": digest})
    await wf.close_session(state["application_id"])  # the browser is not kept open while a human decides
    return {"questions": []}


# CAPMAP:BEGIN feature.hitl_approval_gate
async def approval_gate(wf, state: dict) -> dict:
    """Pause until the human approves/edits/rejects on the web page. Resume value carries the minted token."""
    decision = interrupt({"kind": "approval", "application_id": state["application_id"]})
    return {"decision": decision, "submit_error": None}


async def submit(wf, state: dict) -> dict:
    try:
        await wf.submit(state["application_id"], state["decision"]["token"])
    except ApplyGuardError as exc:
        return {"submit_error": {"type": type(exc).__name__, "message": str(exc)}}
    return {"submit_error": None}


# CAPMAP:END feature.hitl_approval_gate


async def record_outcome(wf, state: dict) -> dict:
    """Write human-approved answers to long-term memory only after a successful submission (ADR 008)."""
    app = wf.get(state["application_id"])
    stored = []
    if app["status"] == "submitted" and wf.settings.answer_bank_enabled:
        for fid, item in app["payload"].items():
            if item.get("source") == "human" and item.get("value") and item.get("category") in {"allowed", "free_text"} and item.get("type") != "file" and is_question_like(item["label"]):
                if wf.answer_bank.store_approved(state["application_id"], item["label"], str(item["value"]), item.get("type") or "text", item["category"]):
                    stored.append(fid)
    wf.audit(state, "agent", "record_outcome", "allow", {"status": app["status"], "outcome": app["outcome"], "answer_bank_writes": stored})
    return {}
