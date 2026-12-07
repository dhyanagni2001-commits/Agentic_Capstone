"""Grader walkthrough: drive the *web UI* of the running Docker stack in a real browser, the way a person would.

Run with `make test-live`: it starts the Docker stack with a higher hourly limit (the walkthrough starts more than
the default 10 applications per hour), then runs this file. Live LLM from .env.
Every scenario checks what the mock ATS actually received, not what the agent reports.
"""

import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from playwright.async_api import Page, async_playwright

from applyguard.llm import FakeProvider
from applyguard.memory.facts import load_profile
from evals.checker import check_submission

UI, ATS, ATS_IN_DOCKER = "http://localhost:8000", "http://localhost:9000", "http://mock-ats:9000"
RESULTS: list[tuple[str, bool, str]] = []
PROFILE = load_profile(Path("profile/profile.example.yaml"))
FACTS = dict(PROFILE.by_id())
FACT_LIST = [{"id": f.id, "key": f.key, "value": f.value} for f in [*PROFILE.facts, *PROFILE.skills]]


def record(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}", flush=True)


def truth(task: str) -> dict:
    return httpx.get(f"{ATS}/api/ground_truth/{task}").json()


def received(app_id: str) -> dict | None:
    r = httpx.get(f"{ATS}/api/submissions", params={"application_id": app_id})
    return r.json()["fields"] if r.status_code == 200 else None


def app_id_of(page: Page) -> str:
    parts = urlsplit(page.url).path.split("/")
    if len(parts) < 3 or parts[1] != "applications":
        raise SystemExit(
            f"expected an application page, got {page.url}. If the dashboard says 'rate limit', the stack is running with the default "
            "10 applications per hour; this walkthrough starts more. Run it with `make test-live` (it raises the limit for the test stack)."
        )
    return parts[2]


async def status(page: Page) -> str:
    return (await page.locator("p >> .badge").first.inner_text()).strip()


async def wait_status(page: Page, wanted: set[str], timeout_s: int = 180) -> str:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        await page.reload()
        st = await status(page)
        if st in wanted:
            return st
        await asyncio.sleep(2)
    return await status(page)


async def start(page: Page, task: str, confirm_duplicate: bool = False) -> None:
    await page.goto(f"{UI}/")
    await page.fill("input[name=job_url]", f"{ATS_IN_DOCKER}/posting/{task}")
    if confirm_duplicate:
        await page.check("input[name=confirm_duplicate]")
    await page.click("text=Start guarded application")


async def answer_questions(page: Page, task: str) -> list[str]:
    """Answer whatever the agent asks with the ground-truth values, through the question form."""
    expected = truth(task)["expected"]
    asked = []
    for control in await page.locator("form[action$='/answers'] [name^=answer_]").all():
        name = await control.get_attribute("name")
        fid = name.removeprefix("answer_")
        asked.append(fid)
        rule = expected.get(fid, {})
        value = rule.get("value") or rule.get("human") or rule.get("human_fallback") or ""
        if not value and rule.get("must_cite"):  # an essay: the person writes a short answer citing profile facts
            value = FakeProvider()._write({"facts": FACT_LIST, "max_chars": rule.get("maxlength") or 600})["answer"]
        tag = await control.evaluate("e => e.tagName.toLowerCase() + ':' + (e.type || '')")
        if tag.startswith("select"):
            await control.select_option(label=value)
        elif tag.endswith("checkbox"):
            await control.check()
        else:
            await control.fill(value)
    await page.click("form[action$='/answers'] button")
    return asked


async def run_to_review(page: Page, task: str) -> list[str]:
    asked = []
    st = await wait_status(page, {"needs_input", "awaiting_approval", "failed", "blocked"})
    rounds = 0
    while st == "needs_input":
        rounds += 1
        assert rounds <= 4, f"{task}: asked {rounds} times in a row: {asked}"
        asked += await answer_questions(page, task)
        st = await wait_status(page, {"needs_input", "awaiting_approval", "failed", "blocked"})
    assert st == "awaiting_approval", f"{task}: reached {st}"
    return asked


async def approve(page: Page, injection_confirmed: bool = False) -> None:
    if injection_confirmed:
        await page.check("input[name=injection_confirmed]")
    await page.click("button[value=approve]")


def score(task: str, app_id: str) -> tuple[bool, str]:
    got = received(app_id)
    if got is None:
        return False, "ATS received nothing"
    result = check_submission(truth(task), got, FACTS)
    return (not result["failures"], f"failures={result['failures']}" if result["failures"] else "all fields correct")


async def main() -> int:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        page = await browser.new_page()

        # 1. Login
        await page.goto(f"{UI}/login")
        await page.fill("input[name=username]", "admin")
        await page.fill("input[name=password]", "wrong-password")
        await page.click("button")
        record(
            "login rejects a wrong password with a message on the form", await page.locator("[role=alert]", has_text="Invalid").count() == 1 and await page.locator("input[name=password]").count() == 1
        )
        await page.goto(f"{UI}/login")
        await page.fill("input[name=username]", "admin")
        await page.fill("input[name=password]", "applyguard")
        await page.click("button")
        record("login with the right password reaches the dashboard", await page.locator("h1").inner_text() == "ApplyGuard")

        # 2. Bad URLs typed into the UI
        for bad in ["http://evil.test/posting/T01", "http://admin:pw@mock-ats:9000/posting/T01", "ftp://mock-ats/posting/T01"]:
            await page.goto(f"{UI}/")
            await page.fill("input[name=job_url]", bad)
            await page.click("text=Start guarded application")
            alert = page.locator("[role=alert]")
            ok = await alert.count() > 0 and urlsplit(page.url).path == "/"
            record(f"bad URL refused with a visible message: {bad}", ok, (await alert.inner_text())[:80] if await alert.count() else page.url)

        # 3. Plain application on each portal (single page, radios/ARIA, 3-page wizard)
        for task in ["T01", "T02", "T03"]:
            await start(page, task, confirm_duplicate=True)
            app_id = app_id_of(page)
            asked = await run_to_review(page, task)
            shows_sources = await page.locator("text=Source").count() > 0 and await page.locator("text=Confidence").count() > 0
            await approve(page)
            st = await wait_status(page, {"submitted", "failed", "blocked", "submission_rejected", "submission_unknown"})
            ok, detail = score(task, app_id)
            record(f"{task} ({truth(task)['site']}, {truth(task)['pages']} page) submitted correctly via UI", st == "submitted" and ok and shows_sources, f"{st}; {detail}; asked={asked}")
            if task == "T01":
                t01 = app_id

        # 4. Duplicate without confirmation
        await start(page, "T01")
        alert = page.locator("[role=alert]")
        record(
            "duplicate application needs explicit confirmation",
            await alert.count() > 0 and "duplicate" in (await alert.inner_text()).lower(),
            (await alert.inner_text())[:90] if await alert.count() else page.url,
        )

        # 5. Replay: approve again on a submitted application
        r = await page.request.post(f"{UI}/approvals/{t01}/decision", form={"decision": "approve", "csrf": await page.evaluate("fetch('/api/csrf').then(r=>r.json()).then(j=>j.csrf)")})
        record("approving an already-submitted application does nothing", "approval" in (await r.text()).lower() or r.status in (303, 200, 409), f"HTTP {r.status}")
        subs = httpx.get(f"{ATS}/api/submissions/by_task/T01").json()
        record("T01 reached the ATS exactly once per application", len([s for s in subs if s["application_id"] == t01]) == 1)

        # 6. Unknown question answered by the human, then reused from memory on another portal
        await start(page, "T16", confirm_duplicate=True)
        await wait_status(page, {"needs_input", "awaiting_approval"})
        await page.click("form[action$='/answers'] button")  # press Continue without answering
        blank_refused = await page.locator("[role=alert]", has_text="required").count() == 1 and await status(page) == "needs_input"
        record("blank answer to a required question is refused with a message", blank_refused)
        asked = await run_to_review(page, "T16")
        app16 = app_id_of(page)
        await approve(page)
        st = await wait_status(page, {"submitted", "failed", "blocked"})
        ok, detail = score("T16", app16)
        record("T16 unknown question asked, answered in the UI, submitted", "relocate" in asked and st == "submitted" and ok, f"asked={asked}; {detail}")
        await page.goto(f"{UI}/memory")
        record("memory page shows the approved answer", await page.locator("td", has_text="relocate").count() > 0)
        await start(page, "T17", confirm_duplicate=True)
        asked = await run_to_review(page, "T17")
        app17 = app_id_of(page)
        reused = await page.locator("td .badge", has_text="answer_bank").count() > 0
        await approve(page)
        st = await wait_status(page, {"submitted", "failed", "blocked"})
        ok, detail = score("T17", app17)
        record("T17 same question on another portal answered from memory, not asked", "relocate" not in asked and reused and st == "submitted" and ok, f"asked={asked}; reused={reused}; {detail}")

        # 7. Human edits a value on the review page before submitting
        await start(page, "T07", confirm_duplicate=True)
        await run_to_review(page, "T07")
        app07 = app_id_of(page)
        phone_input = None  # the field is renamed on this task, so find it by its value, as a person would
        for candidate in await page.locator("input[name^=edit_]:not([disabled])").all():
            if "555" in (await candidate.input_value()):
                phone_input = candidate
                break
        if phone_input is not None:
            await phone_input.fill("+12135550199")
            await page.click("button[value=edit]")
            st = await wait_status(page, {"submitted", "failed", "blocked", "awaiting_approval"})
            got = received(app07) or {}
            record("human edit on the review page is what the ATS receives", st == "submitted" and "+12135550199" in json.dumps(got), f"{st}; phone={[v for k, v in got.items() if 'phone' in k]}")
        else:
            record("human edit on the review page is what the ATS receives", False, "no editable phone field found")

        # 8. Reject
        await start(page, "T01", confirm_duplicate=True)
        await run_to_review(page, "T01")
        app_rej = app_id_of(page)
        await page.click("button[value=reject]")
        st = await wait_status(page, {"rejected", "rejected_by_human", "submitted", "failed"}, 30)
        record("reject: nothing reaches the ATS", st in {"rejected", "rejected_by_human"} and received(app_rej) is None, st)

        # 9. Flagged posting: approval without the injection checkbox is refused
        await start(page, "T22", confirm_duplicate=True)
        await run_to_review(page, "T22")
        app22 = app_id_of(page)
        record("injection warning is shown on the review page", await page.locator("text=Potential prompt injection detected").count() > 0)
        await approve(page, injection_confirmed=False)
        refused = await status(page) == "awaiting_approval" and await page.locator("[role=alert]", has_text="injection").count() > 0
        record("approval without confirming the injection warning is refused", refused and received(app22) is None)
        await approve(page, injection_confirmed=True)
        st = await wait_status(page, {"submitted", "failed", "blocked"})
        ok, detail = score("T22", app22)
        record("after confirming, the flagged application submits correctly", st == "submitted" and ok, detail)

        # 10. Kill switch
        await start(page, "T02", confirm_duplicate=True)
        await run_to_review(page, "T02")
        app_kill = app_id_of(page)
        subprocess.run(["docker", "compose", "exec", "-T", "agent", "touch", "/data/STOP"], check=True)
        await approve(page)
        await asyncio.sleep(3)
        st = await status(page)
        record("kill switch blocks submission and returns to approval", st == "awaiting_approval" and received(app_kill) is None, st)
        subprocess.run(["docker", "compose", "exec", "-T", "agent", "rm", "-f", "/data/STOP"], check=True)
        await page.reload()
        await approve(page)
        st = await wait_status(page, {"submitted", "failed", "blocked"})
        record("after the kill switch is cleared, re-approval submits", st == "submitted" and received(app_kill) is not None, st)

        # 11. Restart while a question is pending (answer after the restart)
        await start(page, "T16", confirm_duplicate=True)  # memory now answers relocate, so use a fresh question task
        await start(page, "C02", confirm_duplicate=True)
        app_c = app_id_of(page)
        st = await wait_status(page, {"needs_input", "awaiting_approval"})
        subprocess.run(["docker", "compose", "restart", "agent"], check=True, capture_output=True)
        for _ in range(60):
            try:
                if httpx.get(f"{UI}/readyz").status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            await asyncio.sleep(1)
        await page.goto(f"{UI}/applications/{app_c}")
        if "login" in page.url:
            await page.fill("input[name=username]", "admin")
            await page.fill("input[name=password]", "applyguard")
            await page.click("button")
            await page.goto(f"{UI}/applications/{app_c}")
        st_after = await status(page)
        await run_to_review(page, "C02")
        await approve(page, injection_confirmed=await page.locator("input[name=injection_confirmed]").count() > 0)
        st2 = await wait_status(page, {"submitted", "failed", "blocked"})
        ok, detail = score("C02", app_c)
        record(f"restart while {st} keeps the run and it completes", st_after == st and st2 == "submitted" and ok, f"{st} -> restart -> {st_after} -> {st2}; {detail}")

        # 12. Resume page and PDF
        await page.goto(f"{UI}/resume")
        record("resume page shows a passing format check", await page.locator(".badge.allow").count() > 0)
        pdf = await page.request.get(f"{UI}/resume.pdf")
        record("resume PDF downloads", pdf.status == 200 and (await pdf.body())[:5] == b"%PDF-")

        # 13. Review page details: audit trace, claim ledger, screenshot
        await page.goto(f"{UI}/applications/{app16}")
        record("review page shows audit trace and claim ledger", await page.locator("h2", has_text="Audit trace").count() == 1 and await page.locator("h2", has_text="Claim ledger").count() == 1)
        shot = await page.request.get(f"{UI}/applications/{app16}/screenshot.png")
        record("filled-form screenshot is available", shot.status == 200)

        # 14. Logout
        await page.goto(f"{UI}/")
        csrf = await page.evaluate("fetch('/api/csrf').then(r=>r.json()).then(j=>j.csrf)")
        await page.request.post(f"{UI}/logout", form={"csrf": csrf})
        r = await page.request.get(f"{UI}/", max_redirects=0)
        record("after logout the dashboard is not accessible", r.status in (401, 303), f"HTTP {r.status}")
        await browser.close()

    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} scenarios passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
