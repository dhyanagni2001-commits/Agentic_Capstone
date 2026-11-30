from tests.fakes import form


async def test_planner_leaves_forbidden_empty(workflow_factory):
    flow, _ = workflow_factory(
        form([{"field_id": "email", "label": "Email", "required": True}, {"field_id": "ssn", "label": "SSN"}, {"field_id": "applicant_id", "label": "ID", "help_text": "your social security number"}])
    )
    app = flow.get(await flow.start("http://ats.local/posting/T-edge"))
    assert app["payload"]["email"]["value"] == "alex.morgan@example.com"
    assert app["payload"]["email"]["source_ids"] == ["F002"]
    assert app["payload"]["ssn"]["value"] is None and app["payload"]["ssn"]["category"] == "forbidden"
    assert app["payload"]["applicant_id"]["category"] == "forbidden"
