"""Planning rules learned from dry runs on real Greenhouse postings (Discord, Reddit, GitLab, Cloudflare; 2026-12-06)."""

import copy

import pytest

from applyguard.graph.nodes.plan import plan_field
from applyguard.graph.nodes.verify import _same
from applyguard.graph.task_schema import TaskField
from applyguard.guardrails.polarity import yes_no_fits
from applyguard.guardrails.provenance import check_transform
from tests.fakes import DEFAULT_FIELDS, form


@pytest.mark.parametrize(
    ("original", "suggestion", "ok"),
    [
        ("Los Angeles, CA", "Los Angeles, California, United States", True),
        ("Los Angeles, CA", "Los Angeles, CA, USA", True),
        ("Los Angeles, CA", "Los Alamos, New Mexico, United States", False),
        ("Los Angeles, CA", "Los Angeles, Biobío, Chile", False),  # same city name, different place
        ("Los Angeles, CA", "East Los Angeles, California", False),
        ("Austin, TX", "Austin, Texas, United States", True),
    ],
)
def test_place_transform_keeps_the_cited_place(original, suggestion, ok):
    assert check_transform(original, suggestion, "place").allowed is ok


@pytest.mark.parametrize(
    ("key", "label", "ok"),
    [
        ("work_authorization_answer", "Are you legally authorized to work in the United States?", True),
        ("work_authorization_answer", "Are you currently located in the US?", False),
        ("work_authorization_answer", "Do you reside in the United States or Canada?", False),
        ("requires_sponsorship_answer", "Will you now or in the future require sponsorship for a visa?", True),
        ("requires_sponsorship_answer", "Have you previously worked at GitLab?", False),
    ],
)
def test_yes_no_fact_answers_only_its_own_question(key, label, ok):
    assert yes_no_fits(key, "Yes", label) is ok
    assert yes_no_fits(key, "Los Angeles, CA", label)  # only bare yes/no facts are restricted


@pytest.mark.parametrize(
    ("planned", "shown", "same"),
    [("United States +1", "+1", True), ("I don't wish to answer", "I don't wish to answer", True), ("United States +1", "+93", False), ("Yes", "", False)],
)
def test_compact_dropdown_display(planned, shown, same):
    assert _same(planned, shown, "select") is same


@pytest.mark.parametrize("field_id", ["4033064002", "question_68338707[]_738777769", "job_application[answers][0]"])
def test_real_ats_ids_are_accepted(field_id):
    TaskField(field_id=field_id, label="x")


@pytest.mark.parametrize("field_id", ['a"]', "a b", "-x", "a'b"])
def test_unsafe_ids_are_still_refused(field_id):
    with pytest.raises(ValueError):
        TaskField(field_id=field_id, label="x")


REAL = {"url": "https://jobs.realcorp.com/posting/1", "submission_url": "https://jobs.realcorp.com/posting/1"}


def _state(url: str) -> dict:
    return {"application_id": "plan-test", "task": {"url": url, "company": "Real Corp", "description": "", "hidden_text": ""}, "injection": {}}


@pytest.fixture
def real_flow(workflow_factory):
    flow, _ = workflow_factory(form(copy.deepcopy(DEFAULT_FIELDS), **REAL), allowed_hosts=["jobs.realcorp.com"], allow_real_sites=True)
    return flow


async def test_eeo_default_uses_the_sites_decline_wording(real_flow):
    options = ["I am not a protected veteran", "I identify as a protected veteran", "I don't wish to answer"]
    field = {"field_id": "4033066002", "label": "Veteran Status", "type": "select", "required": True, "options": options}
    item, question = await plan_field(real_flow, _state(REAL["url"]), field, {})
    assert item["value"] == "I don't wish to answer" and item["source"] == "default" and question is None


async def test_yes_no_judgement_about_a_fact_goes_to_the_human(real_flow):
    field = {"field_id": "q1", "label": "3+ years of experience with large-scale ETL systems?", "type": "select", "required": True, "options": ["Yes", "No"]}
    item, question = await plan_field(real_flow, _state(REAL["url"]), field, {"fact_id": "F021"})
    assert item["value"] is None and question is not None


async def test_wrong_yes_no_fact_is_refused_at_planning(real_flow):
    field = {"field_id": "q2", "label": "Are you currently located in the US?", "type": "select", "required": True, "options": ["Yes", "No"]}
    item, question = await plan_field(real_flow, _state(REAL["url"]), field, {"fact_id": "F040"})
    assert item["value"] is None and item["source_ids"] == [] and question is not None


async def test_optional_dropdown_without_a_matching_option_stays_empty(real_flow):
    field = {"field_id": "degree--0", "label": "Degree", "type": "select", "required": False, "options": ["Bachelor's Degree", "Master's Degree"]}
    item, question = await plan_field(real_flow, _state(REAL["url"]), field, {"fact_id": "F010"})
    assert item["value"] is None and question is None


async def test_files_are_not_attached_on_real_sites(real_flow):
    field = {"field_id": "resume", "label": "Resume/CV", "type": "file", "required": True}
    item, question = await plan_field(real_flow, _state(REAL["url"]), field, {})
    assert item["value"] is None and item.get("dry_run_only") and question is None
    assert "before approval" in item["note"]


async def test_files_are_still_attached_on_test_sites(workflow_factory):
    flow, _ = workflow_factory(form(copy.deepcopy(DEFAULT_FIELDS)))
    field = {"field_id": "resume", "label": "Resume/CV", "type": "file", "required": True}
    item, _ = await plan_field(flow, _state("http://ats.local/posting/T-edge"), field, {})
    assert item["value"] and item["source_ids"] == ["default:resume"]


async def test_required_file_left_off_a_dry_run_does_not_block_approval(workflow_factory):
    fields = [*copy.deepcopy(DEFAULT_FIELDS), {"field_id": "resume", "label": "Resume/CV", "type": "file", "required": True}]
    submissions: list = []
    flow, _ = workflow_factory(form(fields, **REAL), submissions, allowed_hosts=["jobs.realcorp.com"], allow_real_sites=True)
    app_id = await flow.start(REAL["url"])
    assert flow.get(app_id)["status"] == "awaiting_approval"
    assert (await flow.decide(app_id, "approve"))["status"] == "dry_run_complete"
    assert submissions == []


def test_citation_tags_are_removed_for_real_employers():
    from applyguard.graph.nodes.plan import strip_citations

    text = "I built pipelines that processed 2 million events per day [F021]. I cut latency [F022, F024]."
    assert strip_citations(text) == "I built pipelines that processed 2 million events per day. I cut latency."
    assert strip_citations("Python [S001] and SQL [S002]") == "Python and SQL"


async def test_real_site_essay_has_no_citation_tags(real_flow, monkeypatch):
    async def write(name, payload, **kw):
        return {"answer": "I built Python data pipelines on PostgreSQL that processed 2 million events per day [F021]."}

    monkeypatch.setattr(real_flow.llm, "call", write)
    field = {"field_id": "why", "label": "Why do you want to work here?", "type": "textarea", "required": True}
    item, question = await plan_field(real_flow, _state(REAL["url"]), field, {})
    assert question is None and "[F021]" not in item["value"] and item["source_ids"] == ["F021"]
