"""ALLOW_REAL_SITES: a real employer site is never submitted to. Enforced twice: in the settings and at submit time."""

import copy

import pytest
from pydantic import ValidationError

from applyguard.config import is_real_site
from tests.conftest import make_settings
from tests.fakes import DEFAULT_FIELDS, form


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "mock-ats", "ats.local", "x.test", "a.example", "b.invalid", "c.localhost", "MOCK-ATS", "localhost."])
def test_test_hosts_are_not_real(host):
    assert not is_real_site(host)


@pytest.mark.parametrize("host", ["boards.greenhouse.io", "jobs.lever.co", "example.com", "localhost.evil.com", "mock-ats.com", "ats.local.evil.com", "", None])
def test_everything_else_is_real(host):
    assert is_real_site(host)  # unknown or empty hosts count as real: fail closed


def test_real_host_without_the_flag_refuses_to_start(tmp_path):
    with pytest.raises(ValidationError, match="ALLOW_REAL_SITES"):
        make_settings(tmp_path, allowed_hosts=["localhost", "boards.greenhouse.io"])


def test_allow_real_sites_forces_dry_run(tmp_path):
    settings = make_settings(tmp_path, allowed_hosts=["localhost", "boards.greenhouse.io"], allow_real_sites=True, dry_run=False)
    assert settings.dry_run is True


async def test_submit_to_a_real_site_is_skipped_even_if_dry_run_was_switched_off(workflow_factory):
    """Defence in depth: someone flips dry_run off at runtime; the submit step still refuses a real host."""
    submissions = []
    flow, _ = workflow_factory(
        form(copy.deepcopy(DEFAULT_FIELDS), url="http://jobs.realcorp.com/posting/1", submission_url="http://jobs.realcorp.com/apply/1"),
        submissions,
        allowed_hosts=["jobs.realcorp.com"],
        allow_real_sites=True,
    )
    flow.settings.dry_run = False
    app_id = await flow.start("http://jobs.realcorp.com/posting/1")
    assert flow.get(app_id)["status"] == "awaiting_approval"
    assert (await flow.decide(app_id, "approve"))["status"] == "dry_run_complete"
    assert submissions == []
