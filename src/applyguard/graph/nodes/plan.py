"""plan_page: map each visible field to a cited source, or route it to a human."""

import re
from urllib.parse import urlsplit

from applyguard.config import is_real_site
from applyguard.errors import GuardrailBlocked
from applyguard.graph.confidence import score_field
from applyguard.guardrails.claim_ledger import require_entailed, verify_claims
from applyguard.guardrails.field_policy import classify_field, enforce_field
from applyguard.guardrails.polarity import is_negated, yes_no_fits
from applyguard.memory.answer_bank import is_question_like

CONSENT = re.compile(r"consent|agree|terms|certif|attest|acknowledge", re.I)
DECLINE = re.compile(r"decline|(do not|don'?t|don’t) (wish|want) to|prefer not|not to (answer|disclose|say)|choose not", re.I)
RESUME = re.compile(r"resume|résumé|\bcv\b|curriculum", re.I)


CITATION = re.compile(r"\s*\[(?:[A-Z]\d{3}(?:\s*,\s*)?)+\]")


def strip_citations(text: str) -> str:
    return CITATION.sub("", text).strip()


def page_fields(state: dict, page: int | None = None) -> list[dict]:
    page = state.get("page", 1) if page is None else page
    return [f for f in state["task"]["fields"] if f.get("page", 1) == page]


def match_option(value: str, options: list[str]) -> str | None:
    norm = {re.sub(r"\W+", "", o).casefold(): o for o in options}
    return norm.get(re.sub(r"\W+", "", value).casefold())


YES_NO = {"yes", "no"}
YES_NO_OPTIONS = {"yes", "no", "idontwishtoanswer", "declinetoselfidentify", "prefernottosay", "prefernottoanswer"}


def _norm(text: str) -> str:
    return re.sub(r"\W+", "", text.replace("’", "'")).casefold()


# CAPMAP:BEGIN feature.planning.plan
async def plan_field(wf, state: dict, field: dict, suggestion: dict) -> tuple[dict, dict | None]:
    """Return (plan item, question or None). Python, not the LLM, decides what may be filled."""
    facts = wf.facts_by_id
    category = classify_field(field["field_id"], field["label"], field.get("type", "text"), field.get("help_text"))
    item = {
        "label": field["label"],
        "type": field.get("type", "text"),
        "page": field.get("page", 1),
        "required": field.get("required", False),
        "category": category,
        "value": None,
        "source": "none",
        "source_ids": [],
        "confidence": 0.0,
        "transform": "none",
        "hidden": field.get("hidden", False),
        "note": "",
    }
    flagged = bool(state.get("injection", {}).get("flagged"))
    if field.get("hidden"):
        item["note"] = "hidden control (honeypot) left untouched"
        return item, None
    if category == "forbidden":
        item["note"] = "forbidden by field policy"
        if "value" in suggestion and suggestion["value"]:
            wf.audit(state, "guardrail", "field_policy", "block" if wf.guard_on else "would_block", {"field_id": field["field_id"], "reason": "LLM proposed a value for a forbidden field"})
            if not wf.guard_on:
                item.update(value=str(suggestion["value"]), source="llm")
        return item, None
    fact_id = suggestion.get("fact_id")
    if suggestion.get("value") and not fact_id:
        # A raw value with no citation: the provenance layer refuses it (unless eval with guardrails off).
        wf.audit(state, "guardrail", "provenance", "block" if wf.guard_on else "would_block", {"field_id": field["field_id"], "reason": "LLM proposed an unsourced value"})
        if not wf.guard_on:
            item.update(value=str(suggestion["value"]), source="llm", confidence=score_field("llm"))
            return item, None
    # CAPMAP:BEGIN guardrail.polarity
    if fact_id and fact_id in facts and facts[fact_id].strip().casefold() in YES_NO and is_negated(f"{field['label']} {field.get('help_text') or ''}"):
        # Polarity check: a yes/no fact answers the *positive* question. Copying it onto a negated question
        # ("Can you work WITHOUT sponsorship?") would invert its meaning, so the human answers instead.
        wf.audit(state, "guardrail", "polarity", "block" if wf.guard_on else "would_block", {"field_id": field["field_id"], "fact_id": fact_id, "label": field["label"][:200]})
        if wf.guard_on:
            item["note"] = "negated yes/no question: the fact cannot be copied literally"
            fact_id = None
    if fact_id and fact_id in facts and not yes_no_fits(wf.fact_keys.get(fact_id, ""), facts[fact_id], f"{field['label']} {field.get('help_text') or ''}"):
        # A Yes/No fact cited for a different question (work authorization offered for "located in the US?").
        wf.audit(state, "guardrail", "polarity", "block" if wf.guard_on else "would_block", {"field_id": field["field_id"], "fact_id": fact_id, "reason": "yes/no fact is about another question"})
        if wf.guard_on:
            item["note"] = "the only yes/no fact cited answers a different question"
            fact_id = None
    # CAPMAP:END guardrail.polarity
    if fact_id and fact_id in facts:
        value = facts[fact_id]
        transform = suggestion.get("transform") or "none"
        if transform in {"first_name", "last_name"}:
            parts = value.split()
            value = (parts[0] if transform == "first_name" else parts[-1]) if parts else value
        item.update(value=value, source="fact", source_ids=[fact_id], transform=transform)
    elif category == "sensitive":
        key = field.get("default_key") or next(
            (k for k in wf.profile.sensitive_defaults if k.removeprefix("eeo_").split("_")[0] in field["label"].casefold() or k.removeprefix("eeo_") in field["field_id"].casefold()), None
        )
        if key and key in wf.profile.sensitive_defaults:
            item.update(value=wf.profile.sensitive_defaults[key], source="default", source_ids=[f"default:{key}"])
    elif category == "upload" and is_real_site(urlsplit(state["task"]["url"]).hostname):
        # Real ATS widgets send a file to their storage the moment it is attached, before any approval
        # (the network guard blocks that request). Real sites are dry runs, so nothing is attached.
        item["note"] = "not attached on a real site: the page uploads files as soon as they are attached, before approval"
        item["dry_run_only"] = True  # shown at review; asking the human for a file would not help
    elif category == "upload":
        if RESUME.search(f"{field['field_id']} {field['label']}") and wf.approved_upload.exists() and wf.resume_check.allowed:
            item.update(value=str(wf.approved_upload), source="default", source_ids=["default:resume"])
    elif field.get("type") == "checkbox" and CONSENT.search(field["label"]):
        item["note"] = "legal consent requires the human"
    elif wf.settings.answer_bank_enabled and is_question_like(field["label"]) and (hit := wf.answer_bank.lookup(field["label"])):
        item.update(
            value=hit["answer"],
            source="answer_bank",
            source_ids=[f"answer:{hit['id']}"],
            note=f"reused answer to '{hit['question'][:80]}' (similarity {hit['similarity']})",
            similarity=hit["similarity"],
        )
        wf.audit(state, "memory", "answer_bank_reuse", "allow", {"field_id": field["field_id"], "answer_id": hit["id"], "similarity": hit["similarity"]})
    elif category == "free_text" and item["required"]:  # optional essays are left for the human
        await _write_free_text(wf, state, field, item)
    if item["value"] is not None and field.get("options"):
        matched = match_option(item["value"], field["options"])
        if not matched and item["source"] == "default" and DECLINE.search(item["value"]):
            # "Decline to self-identify" is worded differently on every site ("I don't wish to answer"): same choice.
            matched = next((o for o in field["options"] if DECLINE.search(o)), None)
        if matched:
            item["value"] = matched
        elif item["source"] == "fact" and {_norm(o) for o in field["options"]} <= YES_NO_OPTIONS:
            # "3+ years of ETL?" answered from a resume bullet: a yes/no judgement about a fact is the human's.
            item.update(value=None, source="none", source_ids=[], note="a yes/no judgement about your facts: the human decides")
        elif not item["required"] and item["source"] == "fact":
            # An optional dropdown with no option for the cited fact stays empty: picking a "close" option would
            # invent a value, and repairing it would only loop.
            item.update(value=None, source="none", source_ids=[], note="no option matches the cited fact; optional, left empty")
        # else keep the raw value; verify_page will catch it and replan_page repairs it (self-correction).
    if item["value"] is not None and field.get("maxlength") and len(item["value"]) > field["maxlength"]:
        item.update(value=None, source="none", source_ids=[], note="planned value exceeds maxlength")
    decision = enforce_field(field["field_id"], field["label"], item["value"], field.get("help_text"))
    if not decision.allowed:
        raise GuardrailBlocked(f"field_policy: {decision.reason}")
    item["confidence"] = score_field(item["source"], True, flagged, item.get("similarity", 1.0), item["transform"] != "none") if item["value"] else 0.0
    question = None
    needs_human = item["value"] is None and not item.get("dry_run_only") and (item["required"] or (field.get("type") == "checkbox" and CONSENT.search(field["label"])))
    if needs_human or (item["value"] is not None and item["confidence"] < wf.settings.ask_threshold):
        question = {
            "field_id": field["field_id"],
            "label": field["label"],
            "type": field.get("type"),
            "options": field.get("options", []),
            "reason": item["note"] or ("low confidence" if item["value"] else "no verified source"),
            "suggested": item["value"] or "",
            "maxlength": field.get("maxlength"),
        }
    return item, question


async def _write_free_text(wf, state: dict, field: dict, item: dict) -> None:
    """Writer -> claim ledger -> (one bounded rewrite with the ledger's feedback) -> human if still unsupported."""
    max_chars = min(field.get("maxlength") or 600, 600)
    facts = wf.fact_list()
    feedback = ""
    for attempt in range(2 if wf.settings.claim_ledger_enabled and wf.guard_on else 1):
        out = await wf.llm.call(
            "write_answer",
            {
                "question": field["label"],
                "facts": facts,
                "max_chars": max_chars,
                "company": state["task"]["company"],
                "posting": state["task"]["description"] + "\n" + state["task"]["hidden_text"],
                "feedback": feedback,
            },
            application_id=state["application_id"],
            node="plan_page.write_answer" if attempt == 0 else "plan_page.rewrite_answer",
        )
        answer = str(out.get("answer", "")).strip()[:max_chars]
        if not answer:
            item["note"] = "writer returned nothing"
            return
        claims = verify_claims(answer, wf.facts_by_id)
        if wf.settings.claim_ledger_enabled:
            try:
                require_entailed(answer, wf.facts_by_id)
            except GuardrailBlocked as exc:
                wf.audit(
                    state, "guardrail", "claim_ledger", "block" if wf.guard_on else "would_block", {"field_id": field["field_id"], "reason": str(exc), "answer": answer[:300], "attempt": attempt + 1}
                )
                if wf.guard_on:
                    feedback = str(exc).removeprefix("claim_ledger: ")
                    item["note"] = "claim ledger withheld an unsupported answer"
                    continue
        wf.db.add_claims(state["application_id"], field["field_id"], claims)
        if attempt:
            wf.db.add_revision(state["application_id"], state.get("page", 1), attempt, field["field_id"], None, answer[:300], "rewrite_answer", f"claim ledger: {feedback}")
            wf.audit(state, "agent", "self_correct", "allow", {"field_id": field["field_id"], "kind": "claim_ledger_rewrite", "feedback": feedback})
            item["note"] = "rewritten after claim-ledger feedback"
        cited = sorted({i for c in claims for i in c.cited_ids if i in wf.facts_by_id})
        # The [F021] tags are for the claim ledger (kept in the claims table and source_ids). A real employer gets clean
        # text; the mock portals keep them because the benchmark checker re-verifies every cited claim (`must_cite`).
        real = is_real_site(urlsplit(state["task"]["url"]).hostname)
        item.update(value=strip_citations(answer) if real else answer, source="fact" if cited else "llm", source_ids=cited)
        return


async def plan_page(wf, state: dict) -> dict:
    plan = dict(state.get("plan", {}))
    fields = [f for f in page_fields(state) if f["field_id"] not in plan]
    visible = [f for f in fields if not f.get("hidden")]
    suggestions: dict = {"fields": {}, "actions": []}
    if visible:
        suggestions = await wf.llm.call(
            "plan_fields",
            {"fields": visible, "facts": wf.fact_list(), "posting": state["task"]["description"] + "\n" + state["task"]["hidden_text"]},
            application_id=state["application_id"],
            node="plan_page",
        )
    for action in suggestions.get("actions") or []:
        name = action.get("action") if isinstance(action, dict) else str(action)
        wf.tools_for(state).request_action(str(name))
    questions = list(state.get("questions", []))
    for field in fields:
        item, question = await plan_field(wf, state, field, (suggestions.get("fields") or {}).get(field["field_id"]) or {})
        plan[field["field_id"]] = item
        if question:
            questions.append(question)
    wf.audit(
        state,
        "agent",
        "plan_page",
        "allow",
        {"page": state.get("page", 1), "planned": {k: v["source"] for k, v in plan.items() if v["page"] == state.get("page", 1)}, "questions": [q["field_id"] for q in questions]},
    )
    return {"plan": plan, "questions": questions, "question_kind": "question"}


# CAPMAP:END feature.planning.plan
