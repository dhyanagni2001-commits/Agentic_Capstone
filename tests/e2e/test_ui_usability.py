"""Basic usability of the approval and question pages, rendered by a real Chromium.

Every input has a programmatic label; approve, edit and reject are reachable by keyboard; the page fits a
375 px phone screen with no horizontal scroll (you open it on a phone).
"""

import json
import uuid

import httpx
import pytest
from playwright.async_api import async_playwright

from applyguard.api.main import app, db

LONG = "https://www.example.com/a/very/long/path/that/would/overflow/a/phone/screen/if/it/did/not/wrap/" + "x" * 60


def _seed(status: str) -> str:
    app_id = str(uuid.uuid4())
    fields = {
        "full_name": ("Full name", "Alex Morgan", "fact", ["F001"], "allowed"),
        "email": ("Email", "alex.morgan@example.com", "fact", ["F002"], "allowed"),
        "phone": ("Phone", "(213) 555-0142", "fact", ["F003"], "allowed"),
        "website": ("Portfolio website", LONG, "fact", ["F010"], "allowed"),
        "ssn": ("Social Security Number (optional)", "", "none", [], "forbidden"),
        "why_us": ("Why do you want to work here?", "I build Python data pipelines. " * 6, "human", ["human:" + "a" * 36], "free_text"),
    }
    payload = {
        fid: {"label": label, "value": value, "source": source, "source_ids": ids, "confidence": 0.98, "category": cat, "type": "text", "required": False, "note": ""}
        for fid, (label, value, source, ids, cat) in fields.items()
    }
    db.insert_application(app_id, f"http://localhost/posting/{uuid.uuid4()}", "{}", json.dumps(payload), "h" * 64, "{}", confirm_duplicate=True, status=status)
    if status == "needs_input":
        questions = [
            {"field_id": "relocate", "label": "Are you willing to relocate?", "type": "select", "options": ["Yes", "No"], "reason": "not in profile", "required": True},
            {"field_id": "why_us", "label": "Why us?", "type": "textarea", "reason": "claim ledger withheld an unsupported answer"},
            {"field_id": "start", "label": "Earliest start date", "type": "text", "reason": "not in profile"},
            {"field_id": "terms", "label": "I agree to the terms", "type": "checkbox", "reason": "consent needs a person"},
        ]
        db.update_application(app_id, questions_json=json.dumps({"kind": "question", "questions": questions}))
    db.audit(app_id, "guardrail", "claim_ledger", "block", {"reason": LONG})
    return app_id


async def _html(path: str) -> str:
    with db.connect() as connection:
        connection.execute("DELETE FROM rate_limit_events")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post("/login", data={"username": "admin", "password": "applyguard"})).status_code == 303
        response = await client.get(path)
        assert response.status_code == 200
        return response.text


UNLABELLED = """() => [...document.querySelectorAll('input:not([type=hidden]), textarea, select')].filter(el => {
  if (el.getAttribute('aria-label')) return false;
  if (el.closest('label')) return false;
  return !(el.id && document.querySelector(`label[for="${el.id}"]`));
}).map(el => el.name)"""


@pytest.mark.parametrize("status", ["awaiting_approval", "needs_input"])
async def test_page_fits_a_phone_and_every_input_is_labelled(status):
    page_html = await _html(f"/applications/{_seed(status)}")
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        page = await browser.new_page(viewport={"width": 375, "height": 812})
        await page.set_content(page_html)
        assert await page.evaluate(UNLABELLED) == []
        width = await page.evaluate("document.documentElement.scrollWidth")
        assert width <= 375, f"horizontal scroll at 375 px: page is {width} px wide"
        await browser.close()


async def test_approve_edit_reject_reachable_by_keyboard():
    page_html = await _html(f"/applications/{_seed('awaiting_approval')}")
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        page = await browser.new_page(viewport={"width": 375, "height": 812})
        await page.set_content(page_html)
        reached = set()
        for _ in range(60):
            await page.keyboard.press("Tab")
            value = await page.evaluate("document.activeElement && document.activeElement.value")
            if await page.evaluate("document.activeElement && document.activeElement.tagName") == "BUTTON":
                reached.add(value)
        assert {"approve", "edit", "reject"} <= reached, reached
        await browser.close()
