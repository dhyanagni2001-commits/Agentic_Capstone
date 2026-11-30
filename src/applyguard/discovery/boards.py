import asyncio
import html
import re
from dataclasses import dataclass
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urlsplit

import httpx

from applyguard.errors import ExternalServiceError, GuardrailBlocked, InvalidInput

BOARD_HOSTS = {"greenhouse": "boards-api.greenhouse.io", "lever": "api.lever.co"}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def html_to_text(value: str) -> str:
    parser = _TextExtractor()
    parser.feed(html.unescape(value))
    return re.sub(r"\s+", " ", " ".join(parser.parts)).strip()


@dataclass(frozen=True)
class Opening:
    external_id: str
    title: str
    location: str
    url: str
    posted_at: datetime | None
    jd_text: str


# CAPMAP:BEGIN guardrail.discovery_hosts
class BoardClient:
    """Read-only clients whose URL is constructed from a fixed host, never posting data."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None, retries: int = 2):
        self.transport = transport
        self.retries = retries

    async def fetch(self, board: str, slug: str) -> list[Opening]:
        if board not in BOARD_HOSTS or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", slug):
            raise InvalidInput("invalid board or slug")
        host = BOARD_HOSTS[board]
        url = f"https://{host}/v1/boards/{slug}/jobs?content=true" if board == "greenhouse" else f"https://{host}/v0/postings/{slug}?mode=json"
        if urlsplit(url).hostname != host:
            raise GuardrailBlocked("discovery host blocked")
        for attempt in range(self.retries + 1):
            try:
                async with httpx.AsyncClient(
                    transport=self.transport,
                    timeout=httpx.Timeout(15, connect=5),
                    follow_redirects=False,
                ) as client:
                    response = await client.get(url, headers={"Accept": "application/json"})
                if response.is_redirect:
                    raise GuardrailBlocked("discovery redirects are blocked")
                response.raise_for_status()
                if len(response.content) > 10_000_000:
                    raise InvalidInput("board response exceeds 10 MB")
                data = response.json()
                return self._greenhouse(data) if board == "greenhouse" else self._lever(data)
            except (httpx.HTTPError, ValueError) as exc:
                if attempt == self.retries:
                    raise ExternalServiceError(f"{board} board unavailable") from exc
                await asyncio.sleep(0.05 * (2**attempt))
        raise AssertionError("unreachable")

    @staticmethod
    def _greenhouse(data: object) -> list[Opening]:
        if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
            raise InvalidInput("malformed Greenhouse response")
        return [
            Opening(
                str(item["id"]),
                str(item["title"]),
                str(item.get("location", {}).get("name", "")),
                str(item["absolute_url"]),
                _date(item.get("updated_at")),
                html_to_text(str(item.get("content", ""))),
            )
            for item in data["jobs"]
            if isinstance(item, dict) and {"id", "title", "absolute_url"} <= item.keys()
        ]

    @staticmethod
    def _lever(data: object) -> list[Opening]:
        if not isinstance(data, list):
            raise InvalidInput("malformed Lever response")
        return [
            Opening(
                str(item["id"]),
                str(item["text"]),
                str(item.get("categories", {}).get("location", "")),
                str(item["hostedUrl"]),
                _date(item.get("createdAt")),
                html_to_text(str(item.get("descriptionPlain") or item.get("description", ""))),
            )
            for item in data
            if isinstance(item, dict) and {"id", "text", "hostedUrl"} <= item.keys()
        ]


# CAPMAP:END guardrail.discovery_hosts


def _date(value: object) -> datetime | None:
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000).astimezone()
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None
