import os
from pathlib import Path

import pytest

from applyguard.config import Settings
from applyguard.graph.builder import ApplicationWorkflow
from applyguard.memory.db import Database
from applyguard.memory.facts import load_profile
from tests.fakes import FakeDriver

os.environ.setdefault("LLM_PROVIDER", "fake")
PROFILE = Path("profile/profile.example.yaml")


def make_settings(tmp_path: Path, **overrides) -> Settings:
    base = {
        "database_url": f"sqlite:///{tmp_path / 'db.sqlite'}",
        "allowed_hosts": ["ats.local", "localhost", "127.0.0.1"],
        "approval_hmac_secret": "s" * 32,
        "llm_provider": "fake",
        "runs_dir": tmp_path / "runs",
        "kill_switch_file": tmp_path / "stop",
    }
    return Settings(**{**base, **overrides})


def make_workflow(tmp_path: Path, spec: dict, submissions: list | None = None, **overrides) -> tuple[ApplicationWorkflow, Database]:
    settings = make_settings(tmp_path, **overrides)
    database = Database(settings.database_url.get_secret_value())
    factory = lambda on_event: FakeDriver(spec, settings.allowed_hosts, on_event, submissions)  # noqa: E731
    return ApplicationWorkflow(settings, database, load_profile(PROFILE), driver_factory=factory), database


@pytest.fixture
def workflow_factory(tmp_path):
    return lambda spec, submissions=None, **kw: make_workflow(tmp_path, spec, submissions, **kw)
