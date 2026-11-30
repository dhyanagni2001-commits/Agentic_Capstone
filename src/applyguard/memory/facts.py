from pathlib import Path

import yaml
from pydantic import BaseModel, Field, model_validator


class Fact(BaseModel):
    id: str
    key: str = "skill"
    value: str


class Profile(BaseModel):
    version: int
    facts: list[Fact] = Field(default_factory=list)
    skills: list[Fact] = Field(default_factory=list)
    sensitive_defaults: dict[str, str] = Field(default_factory=dict)
    never_fill: list[str] = Field(default_factory=list)
    uploads: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def unique_ids(self) -> "Profile":
        ids = [fact.id for fact in [*self.facts, *self.skills]]
        if not ids:
            raise ValueError("profile requires at least one fact")
        if len(ids) != len(set(ids)):
            raise ValueError("profile fact IDs must be unique")
        return self

    def by_id(self) -> dict[str, str]:
        return {fact.id: fact.value for fact in [*self.facts, *self.skills]}

    def by_key(self) -> dict[str, Fact]:
        return {fact.key: fact for fact in self.facts}


def load_profile(path: Path) -> Profile:
    return Profile.model_validate(yaml.safe_load(path.read_text()))
