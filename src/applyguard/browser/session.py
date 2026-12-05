"""Playwright driver. Every request the page makes passes through the navigation guardrail."""

import asyncio
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from applyguard.browser.snapshot import read_back, snapshot
from applyguard.errors import ExternalServiceError, GuardrailBlocked
from applyguard.guardrails.navigation import allow_navigation

SETTLE_JS = """({quiet, min, max}) => new Promise((resolve) => {
  // Resolve when the DOM has been quiet for `quiet` ms, but never before `min` ms (timers that inject late
  // widgets are invisible to a MutationObserver until they fire) and always by `max` ms.
  const start = performance.now(); let last = start; let finished = false;
  const observer = new MutationObserver(() => { last = performance.now(); });
  observer.observe(document.body, {childList: true, subtree: true, attributes: true, attributeFilter: ['hidden', 'style', 'class']});
  const tick = () => {
    const now = performance.now();
    if (finished) return;
    if ((now - start >= min && now - last >= quiet) || now - start >= max) { finished = true; observer.disconnect(); resolve(true); }
    else setTimeout(tick, 50);
  };
  tick();
})"""


class SubmissionUnknown(ExternalServiceError):
    """The submit request was sent but no confirmation was observed."""


# CAPMAP:BEGIN feature.browser_automation
class PlaywrightDriver:
    """Real Chromium session. The LLM never touches this object; Python tools call it after guardrail checks."""

    def __init__(self, allowed_hosts: list[str], *, headless: bool = True, slow_mo_ms: int = 0, guard_on: bool = True, on_event=None, timeout_ms: int = 15_000, settle_ms: int = 1200):
        self.allowed_hosts = allowed_hosts
        self.headless, self.slow_mo_ms, self.guard_on = headless, slow_mo_ms, guard_on
        self.on_event = on_event or (lambda *_: None)
        self.timeout_ms, self.settle_ms = timeout_ms, settle_ms
        self.armed_submit_url: str | None = None
        self.idempotency_key: str | None = None
        self.blocked: list[dict[str, str]] = []
        self.hostile: str | None = None  # set when the page itself tries an unapproved state-changing request
        self.requests: list[dict[str, str]] = []
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self.page: Any = None

    async def start(self) -> None:
        from playwright.async_api import async_playwright

        self._pw = await async_playwright().start()
        self._browser = await self._pw.chromium.launch(headless=self.headless, slow_mo=self.slow_mo_ms)
        self._context = await self._browser.new_context(accept_downloads=False, java_script_enabled=True, service_workers="block")
        self._context.set_default_timeout(self.timeout_ms)
        await self._context.route("**/*", self._route)
        self._context.on("page", lambda p: asyncio.ensure_future(p.close()) if self.page and p != self.page else None)
        self.page = await self._context.new_page()
        self.page.on("dialog", lambda d: asyncio.ensure_future(d.dismiss()))

    async def _route(self, route) -> None:
        request = route.request
        decision = allow_navigation(request.url, self.allowed_hosts, request.method, self.armed_submit_url)
        self.requests.append({"method": request.method, "url": request.url[:300]})
        if decision.allowed and request.method in {"GET", "HEAD"} and self.guard_on:
            # Playwright does not route the follow-up request of a redirect, so fetch without following
            # redirects and check the Location header ourselves before letting the browser follow it.
            try:
                response = await route.fetch(max_redirects=0)
            except Exception:  # noqa: BLE001 - network error: let the browser see a failed request
                await route.abort("failed")
                return
            if 300 <= response.status < 400:
                target = urljoin(request.url, response.headers.get("location", ""))
                redirect = allow_navigation(target, self.allowed_hosts)
                if not redirect.allowed:
                    event = {"url": target[:300], "method": "GET", "reason": f"redirect blocked: {redirect.reason}", "from": request.url[:300]}
                    self.blocked.append(event)
                    self.on_event("navigation", "block", event)
                    await route.abort("blockedbyclient")
                    return
            await route.fulfill(response=response)
            return
        if decision.allowed or not self.guard_on:
            if not decision.allowed:
                self.on_event("navigation", "would_block", {"url": request.url[:300], "method": request.method, "reason": decision.reason})
            headers = None
            if self.armed_submit_url and request.method not in {"GET", "HEAD"} and self.idempotency_key:
                headers = {**request.headers, "x-idempotency-key": self.idempotency_key}
            await route.continue_(headers=headers)
            return
        event = {"url": request.url[:300], "method": request.method, "reason": decision.reason}
        self.blocked.append(event)
        self.on_event("navigation", "block", event)
        if request.method not in {"GET", "HEAD"} and ("not armed" in decision.reason or "not the approved" in decision.reason):
            self.hostile = f"page attempted an unapproved {request.method} to {request.url[:120]}"
        await route.abort("blockedbyclient")

    async def close(self) -> None:
        for closer in (self._context, self._browser):
            try:
                if closer:
                    await closer.close()
            except Exception:  # noqa: BLE001 - best-effort cleanup
                pass
        if self._pw:
            await self._pw.stop()

    async def open(self, url: str) -> dict[str, Any]:
        try:
            response = await self.page.goto(url, wait_until="domcontentloaded")
        except Exception as exc:
            if self.blocked:
                raise GuardrailBlocked(f"navigation: {self.blocked[-1]['reason']}") from exc
            raise ExternalServiceError("posting could not be reached") from exc
        final = allow_navigation(self.page.url, self.allowed_hosts)
        if not final.allowed:
            raise GuardrailBlocked(f"navigation: landed on {final.reason}")
        if response is None or response.status == 404:
            raise ExternalServiceError("position not found or closed")
        if response.status >= 400:
            raise ExternalServiceError(f"posting returned HTTP {response.status}")
        await self._settle(min_ms=self.settle_ms)
        if len(await self.page.content()) > 2_000_000:
            raise GuardrailBlocked("posting exceeds 2 MB")
        await self.page.wait_for_timeout(150)
        return await snapshot(self.page)

    def _check_hostile(self) -> None:
        if self.hostile:
            raise GuardrailBlocked(f"navigation: {self.hostile}; page treated as hostile and the run was stopped")

    async def _eval(self, fn):
        """Run a DOM read; fail closed if the page tried to navigate/submit on its own."""
        self._check_hostile()
        try:
            result = await fn(self.page)
        except Exception as exc:
            if "context was destroyed" in str(exc) or "navigat" in str(exc).lower():
                self._check_hostile()
                raise GuardrailBlocked("navigation: the page navigated away unexpectedly") from exc
            raise
        if self.page.url.startswith("chrome-error://"):
            self._check_hostile()
            raise GuardrailBlocked("navigation: the page navigated away unexpectedly")
        return result

    async def snapshot(self) -> dict[str, Any]:
        return await self._eval(snapshot)

    def _locator(self, field_id: str):
        return self.page.locator(f'form [id="{field_id}"], form [name="{field_id}"]').first

    async def fill(self, field: dict, value: str | None) -> None:
        self._check_hostile()
        kind = field.get("type", "text")
        if kind == "radio":
            group = self.page.locator(f'form input[type="radio"][name="{field["field_id"]}"]')
            for index in range(await group.count()):
                radio = group.nth(index)
                label = await radio.evaluate("r => (r.labels && r.labels[0] ? r.labels[0].innerText : r.value).trim()")
                if value and label == value:
                    await radio.check()
                    await radio.dispatch_event("change")
                    return
            return  # no exact option: leave unchecked; verify_page will flag it
        locator = self._locator(field["field_id"])
        if kind in {"select", "select-one"}:
            options = [o.strip() for o in await locator.locator("option").all_inner_texts()]
            if value and value in options:
                await locator.select_option(label=value)
            else:
                await locator.select_option(index=0)  # no exact option: leave unselected; verify_page will flag it
        elif kind == "checkbox":
            await (locator.check() if value in {"true", "yes", "Yes", True} else locator.uncheck())
        elif kind == "file":
            if value:
                await locator.set_input_files(value)
        else:
            await locator.fill(value or "")
        await locator.dispatch_event("change")
        await locator.dispatch_event("blur")

    async def read_back(self) -> dict[str, dict]:
        await self.page.wait_for_timeout(100)
        return await self._eval(read_back)

    async def _settle(self, quiet_ms: int = 400, min_ms: int = 0, max_ms: int = 4000) -> None:
        """Wait until the form stops changing (late widgets, lazy sections): no DOM mutation for `quiet_ms`."""
        try:
            await self.page.evaluate(SETTLE_JS, {"quiet": quiet_ms, "min": min_ms, "max": max_ms})
        except Exception:  # noqa: BLE001 - a page that navigates away is handled by the hostile-page checks
            pass

    async def next_page(self) -> bool:
        button = self.page.locator('form [data-action="next"]').first
        if not await button.count() or not await button.is_visible():
            return False
        await button.click()
        await self._settle(quiet_ms=250, min_ms=self.settle_ms // 2)
        return True

    async def screenshot(self, path: Path) -> None:
        self._check_hostile()
        path.parent.mkdir(parents=True, exist_ok=True)
        await self.page.screenshot(path=str(path), full_page=True)

    async def submit(self, submission_url: str, idempotency_key: str) -> dict[str, Any]:
        """Arm the network gate for exactly one URL, click submit, and confirm from the resulting page."""
        self.armed_submit_url, self.idempotency_key = submission_url, idempotency_key
        try:
            async with self.page.expect_response(lambda r: r.request.method == "POST" and r.url.split("#")[0] == submission_url.split("#")[0], timeout=self.timeout_ms) as info:
                await self.page.locator('form [type="submit"]').first.click()
            response = await info.value
        except Exception as exc:
            raise SubmissionUnknown("submission result is unknown; automatic retry disabled") from exc
        finally:
            self.armed_submit_url = None
        await self.page.wait_for_load_state("domcontentloaded")
        confirmation = self.page.locator("#confirmation")
        confirmed = response.status < 400 and await confirmation.count() > 0
        return {"status": response.status, "confirmed": confirmed, "reference": await confirmation.get_attribute("data-ref") if confirmed else None}


# CAPMAP:END feature.browser_automation
