import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from applyguard.discovery.boards import BoardClient, Opening
from applyguard.discovery.filter import filter_opening, load_targets
from applyguard.discovery.fit import Requirement, score_requirements
from applyguard.discovery.ingest import upsert_company, upsert_openings
from applyguard.errors import InvalidInput
from applyguard.memory.db import Database
from applyguard.memory.facts import load_profile

NOW = datetime(2026, 11, 27, 20, tzinfo=UTC)


def opening(title: str, location: str = "Remote - US", external_id: str = "one") -> Opening:
    return Opening(external_id, title, location, "https://boards.greenhouse.io/example/jobs/1", NOW, "Python")


@pytest.mark.asyncio
@pytest.mark.parametrize("board,fixture", [("greenhouse", "greenhouse.json"), ("lever", "lever.json")])
async def test_board_fixtures_and_idempotent_ingest(tmp_path: Path, board: str, fixture: str):
    data = json.loads((Path("tests/fixtures/boards") / fixture).read_text())
    client = BoardClient(httpx.MockTransport(lambda _: httpx.Response(200, json=data)), retries=0)
    fetched = await client.fetch(board, "example")
    assert len(fetched) == 1 and "<" not in fetched[0].jd_text
    database = Database(f"sqlite:///{tmp_path / 'db.sqlite'}")
    upsert_company(database, "company", "Company", board, "example")
    assert upsert_openings(database, "company", fetched)["inserted"] == 1
    assert upsert_openings(database, "company", fetched)["unchanged"] == 1
    changed = [Opening(**{**fetched[0].__dict__, "jd_text": fetched[0].jd_text + " changed"})]
    assert upsert_openings(database, "company", changed)["updated"] == 1


@pytest.mark.asyncio
async def test_discovery_host_and_slug_guard():
    client = BoardClient(httpx.MockTransport(lambda _: httpx.Response(200, json=[])), retries=0)
    with pytest.raises(InvalidInput):
        await client.fetch("ashby", "company")
    with pytest.raises(InvalidInput):
        await client.fetch("lever", "../../evil")


def test_role_filter_fixture_titles():
    targets = load_targets(Path("configs/targets.yaml"))
    included = [
        "Software Engineer, New Grad",
        "Software Developer - Entry Level",
        "Machine Learning Engineer - Early Career",
        "AI Engineer I",
        "Applied Scientist 1",
    ] * 4
    excluded = [
        "Senior Software Engineer",
        "Staff Software Developer",
        "Software Engineer Intern",
        "Principal ML Engineer",
        "Director, AI Engineering",
    ] * 4
    assert len(included + excluded) == 40
    assert all(filter_opening(opening(title), targets, NOW).passed for title in included)
    assert all(not filter_opening(opening(title), targets, NOW).passed for title in excluded)


def test_ambiguous_classifier_called_once_then_cached(tmp_path: Path):
    targets = load_targets(Path("configs/targets.yaml"))
    database = Database(f"sqlite:///{tmp_path / 'db.sqlite'}")
    calls = 0

    def classifier(_: Opening) -> dict[str, str]:
        nonlocal calls
        calls += 1
        return {"level": "entry", "reason": "fixture"}

    item = opening("Software Engineer")
    assert filter_opening(item, targets, NOW, classifier, database).passed
    assert filter_opening(item, targets, NOW, classifier, database).passed
    assert calls == 1
    assert filter_opening(opening("Software Engineer, New Grad", external_id="two"), targets, NOW, classifier, database).passed
    assert calls == 1


def test_not_interested_suppresses_for_30_days(tmp_path: Path):
    targets = load_targets(Path("configs/targets.yaml"))
    database = Database(f"sqlite:///{tmp_path / 'db.sqlite'}")
    upsert_company(database, "acme", "Acme", "greenhouse", "acme")
    item = opening("Software Engineer, New Grad")
    upsert_openings(database, "acme", [item])
    with database.connect() as connection:
        opening_id = connection.execute("SELECT opening_id FROM job_openings").fetchone()[0]
        connection.execute(
            "INSERT INTO opening_feedback(opening_id,action,at) VALUES(?,?,?)",
            (opening_id, "not_interested", NOW.isoformat()),
        )
    assert not filter_opening(item, targets, NOW + timedelta(days=29), db=database, company_id="acme").passed
    fresh = Opening(
        "new-id",
        item.title,
        item.location,
        item.url,
        NOW + timedelta(days=31),
        item.jd_text,
    )
    assert filter_opening(fresh, targets, NOW + timedelta(days=31), db=database, company_id="acme").passed


def test_fit_score_is_fact_backed_and_caps_unmet_must():
    profile = load_profile(Path("profile/profile.example.yaml"))
    good = score_requirements(
        [
            Requirement("Python", "must", "skill"),
            Requirement("MS Computer Science", "must", "education"),
        ],
        profile,
    )
    assert good.score == 100
    assert all(evidence.fact_ids for evidence in good.evidence if evidence.label == "met")
    capped = score_requirements(
        [
            Requirement("Python", "must", "skill"),
            Requirement("European Union work authorization", "must", "authorization"),
        ],
        profile,
    )
    assert capped.score == 40
    assert "unmet_must_authorization" in capped.flags
