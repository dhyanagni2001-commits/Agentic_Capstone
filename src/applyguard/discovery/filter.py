import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator

from applyguard.discovery.boards import Opening
from applyguard.memory.db import Database


class RoleTargets(BaseModel):
    include_title_patterns: list[str]
    exclude_title_patterns: list[str]
    seniority: list[str] = Field(default_factory=list)
    start_window: dict[str, str] = Field(default_factory=dict)

    @field_validator("include_title_patterns", "exclude_title_patterns")
    @classmethod
    def valid_regexes(cls, values: list[str]) -> list[str]:
        for value in values:
            re.compile(value)
        return values


class LocationTargets(BaseModel):
    allow: list[str]


class Targets(BaseModel):
    roles: RoleTargets
    locations: LocationTargets
    min_fit_score: int = Field(ge=0, le=100)
    max_items_per_digest: int = Field(ge=1, le=100)


@dataclass(frozen=True)
class FilterDecision:
    passed: bool
    status: str
    reason: str
    level: str | None = None


def load_targets(path: Path) -> Targets:
    return Targets.model_validate(yaml.safe_load(path.read_text()))


def filter_opening(
    opening: Opening,
    targets: Targets,
    now: datetime | None = None,
    classifier: Callable[[Opening], dict[str, str]] | None = None,
    db: Database | None = None,
    company_id: str | None = None,
) -> FilterDecision:
    """Apply cheap deterministic rules before any cached ambiguous classifier."""
    now = now or datetime.now(UTC)
    if not any(re.search(pattern, opening.title) for pattern in targets.roles.include_title_patterns):
        return FilterDecision(False, "rejected_rules", "title_not_included")
    if any(re.search(pattern, opening.title) for pattern in targets.roles.exclude_title_patterns):
        return FilterDecision(False, "rejected_rules", "title_excluded")
    if not any(location.casefold() in opening.location.casefold() for location in targets.locations.allow):
        return FilterDecision(False, "rejected_rules", "location")
    if opening.posted_at:
        posted = opening.posted_at if opening.posted_at.tzinfo else opening.posted_at.replace(tzinfo=UTC)
        if now - posted > timedelta(hours=48) or posted > now + timedelta(minutes=5):
            return FilterDecision(False, "rejected_rules", "posted_time")
    if db and company_id and _suppressed(db, company_id, opening, now):
        return FilterDecision(False, "suppressed", "not_interested_feedback")
    level = _title_level(opening.title)
    if level is None and classifier:
        result = _cached_classification(db, opening, classifier)
        level = result.get("level", "unknown")
        if level not in {"new_grad", "entry", "early_career", "unknown"}:
            return FilterDecision(False, "rejected_llm", result.get("reason", "level"), level)
    return FilterDecision(True, "passed", "rules_passed", level or "unknown")


def _title_level(title: str) -> str | None:
    lowered = title.casefold()
    if re.search(r"\b(new grad|graduate|entry.?level|early career|junior)\b", lowered):
        return "entry"
    return None


def _cached_classification(
    db: Database | None,
    opening: Opening,
    classifier: Callable[[Opening], dict[str, str]],
) -> dict[str, str]:
    from applyguard.discovery.ingest import content_hash

    digest = content_hash(opening)
    if db:
        with db.connect() as connection:
            cached = connection.execute(
                "SELECT result_json FROM classifier_cache WHERE content_hash=?",
                (digest,),
            ).fetchone()
        if cached:
            return json.loads(cached[0])
    result = classifier(opening)
    if db:
        with db.connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO classifier_cache(content_hash,result_json) VALUES(?,?)",
                (digest, json.dumps(result)),
            )
    return result


def _suppressed(db: Database, company_id: str, opening: Opening, now: datetime) -> bool:
    prefix = re.sub(r"\W+", " ", opening.title.casefold()).strip()
    with db.connect() as connection:
        rows = connection.execute(
            "SELECT o.title,f.at FROM opening_feedback f JOIN job_openings o ON o.opening_id=f.opening_id WHERE o.company_id=? AND f.action='not_interested'",
            (company_id,),
        ).fetchall()
    for title, at in rows:
        then = datetime.fromisoformat(str(at).replace(" ", "T")).replace(tzinfo=UTC)
        if re.sub(r"\W+", " ", title.casefold()).strip() == prefix and now - then < timedelta(days=30):
            return True
    return False
