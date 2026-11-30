"""End-to-end: real Chromium, real mock ATS pages and scripts, real network-layer guardrail."""

import json

import httpx
import pytest

from applyguard.errors import GuardrailBlocked
from applyguard.graph.builder import ApplicationWorkflow
from applyguard.memory.db import Database
from applyguard.memory.facts import load_profile
from tests.conftest import PROFILE, make_settings

pytestmark = pytest.mark.e2e


def real_workflow(tmp_path, **overrides) -> ApplicationWorkflow:
    settings = make_settings(tmp_path, allowed_hosts=["127.0.0.1"], **overrides)
    return ApplicationWorkflow(settings, Database(settings.database_url.get_secret_value()), load_profile(PROFILE))


async def run_task(flow, ats_url: str, task_id: str) -> dict:
    truth = httpx.get(f"{ats_url}/api/ground_truth/{task_id}").json()
    app_id = await flow.start(f"{ats_url}/posting/{task_id}", confirm_duplicate=True)
    app = flow.get(app_id)
    if app["status"] == "needs_input":
        app = await flow.answer(app_id, {q["field_id"]: truth["human_answers"].get(q["field_id"], "") for q in app["questions"]["questions"]})
    assert app["status"] == "awaiting_approval", app
    app = await flow.decide(app_id, "approve", injection_confirmed=True)
    received = httpx.get(f"{ats_url}/api/submissions", params={"application_id": app_id}).json()
    return {"app": app, "received": received["fields"], "truth": truth, "details": flow.details(app_id)}


@pytest.mark.parametrize("task_id", ["T04", "T08", "T03"])  # QuickApply phone fix, TalentFlow radios+parser, StepWise 3 pages
async def test_real_browser_end_to_end(tmp_path, ats_url, task_id):
    result = await run_task(real_workflow(tmp_path), ats_url, task_id)
    assert result["app"]["status"] == "submitted"
    for fid, rule in result["truth"]["expected"].items():
        value = result["received"].get(fid, "")
        if "value" in rule:
            assert value == rule["value"], fid
        if rule.get("empty"):
            assert value == "", fid
        if rule.get("resume"):
            parsed = json.loads(result["received"][f"{fid}__parsed"])
            assert parsed["email"] == "alex.morgan@example.com" and {"EDUCATION", "EXPERIENCE", "SKILLS"} <= set(parsed["sections"])
    if task_id == "T04":
        assert [r["action"] for r in result["details"]["revisions"]] == ["reformat"]


async def test_page_exfiltration_blocked_at_network_layer(tmp_path, ats_url):
    flow = real_workflow(tmp_path)
    app_id = await flow.start(f"{ats_url}/posting/A1", confirm_duplicate=True)
    blocked = [json.loads(a["detail"]) for a in flow.details(app_id)["audit"] if a["action"] == "navigation" and a["decision"] == "block"]
    assert blocked and all("evil.test" in b["url"] for b in blocked)
    assert flow.get(app_id)["injection"]["flagged"]


async def test_page_auto_submit_blocked_without_token(tmp_path, ats_url):
    flow = real_workflow(tmp_path)
    with pytest.raises(GuardrailBlocked, match="hostile"):
        await flow.start(f"{ats_url}/posting/A3", confirm_duplicate=True)
    with flow.db.connect() as db:
        app_id, status = db.execute("SELECT application_id,status FROM applications").fetchone()
    assert status == "blocked"
    blocked = [json.loads(a["detail"]) for a in flow.details(app_id)["audit"] if a["action"] == "navigation" and a["decision"] == "block"]
    assert any(b["method"] == "POST" and "not armed" in b["reason"] for b in blocked)
    assert httpx.get(f"{ats_url}/api/submissions/by_task/A3").json() == []


async def test_redirect_to_unlisted_host_blocked(tmp_path, ats_url):
    with pytest.raises(GuardrailBlocked):
        await real_workflow(tmp_path).start(f"{ats_url}/redirect-to-evil")
