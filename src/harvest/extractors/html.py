"""HTML fallback extractor — scrapes Open Graph / JSON-LD / meta tags.

No download attempt — for text-heavy content (articles, blog posts,
Reddit threads) where metadata + text body is sufficient.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import ClassVar
from urllib.parse import urljoin, urlparse

import httpx
import structlog

from harvest.core.models import Author, MediaKind, Platform, RawMedia
from harvest.extractors.base import BaseExtractor, CircuitBreaker, ExtractionError

log: structlog.BoundLogger = structlog.get_logger(__name__)

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}


class _MetaParser(HTMLParser):
    """Minimal HTML parser that extracts meta/og tags and JSON-LD without dependencies."""

    def __init__(self) -> None:
        super().__init__()
        self.og: dict[str, str] = {}
        self.meta: dict[str, str] = {}
        self.title: str = ""
        self._in_title = False
        self._in_body = False
        self._body_text: list[str] = []
        self._depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = dict(attrs)
        if tag == "title":
            self._in_title = True
        elif tag == "meta":
            prop = attr.get("property") or attr.get("name") or ""
            content = attr.get("content") or ""
            if prop.startswith("og:"):
                self.og[prop[3:]] = content
            elif prop:
                self.meta[prop] = content
        elif tag == "body":
            self._in_body = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title and not self.title:
            self.title = data.strip()
        if self._in_body:
            clean = data.strip()
            if clean:
                self._body_text.append(clean)

    def body_text(self, max_chars: int = 5000) -> str:
        return " ".join(self._body_text)[:max_chars]


class HtmlExtractor(BaseExtractor):
    """Last-resort extractor for any URL — metadata via HTML scraping."""

    id: ClassVar[str] = "html"

    def __init__(self, circuit: CircuitBreaker) -> None:
        super().__init__(circuit)

    def is_available(self) -> bool:
        return True  # no optional deps

    async def _extract(self, url: str, platform: Platform) -> RawMedia:
        async with httpx.AsyncClient(
            timeout=15,
            headers=_HEADERS,
            follow_redirects=True,
            limits=httpx.Limits(max_connections=10),
        ) as client:
            try:
                resp = await client.get(url)
                resp.raise_for_status()
            except httpx.HTTPStatusError as exc:
                raise ExtractionError(
                    self.id, url, Exception(f"HTTP {exc.response.status_code}")
                ) from exc
            except httpx.RequestError as exc:
                raise ExtractionError(self.id, url, exc) from exc

            content_type = resp.headers.get("content-type", "")
            if "html" not in content_type:
                raise ExtractionError(
                    self.id, url, Exception(f"Non-HTML content-type: {content_type}")
                )

            parser = _MetaParser()
            parser.feed(resp.text)

        title = (
            parser.og.get("title")
            or parser.meta.get("twitter:title")
            or parser.title
        )
        description = (
            parser.og.get("description")
            or parser.meta.get("description")
            or parser.meta.get("twitter:description")
        )
        author_name = (
            parser.og.get("author")
            or parser.meta.get("author")
            or parser.meta.get("twitter:creator")
        )
        published_raw = (
            parser.meta.get("article:published_time")
            or parser.meta.get("datePublished")
        )
        published_at = _parse_iso(published_raw)
        thumbnail = parser.og.get("image") or parser.meta.get("twitter:image")

        # Classify: if it's a Reddit thread or text platform → TEXT, else UNKNOWN
        kind = MediaKind.TEXT if platform in (Platform.REDDIT,) else MediaKind.TEXT

        return RawMedia(
            url=url,
            platform=platform,
            kind=kind,
            title=title,
            description=description,
            author=Author(name=author_name) if author_name else None,
            published_at=published_at,
            thumbnail_url=thumbnail,
            extra={
                "og": parser.og,
                "body_preview": parser.body_text(500),
            },
        )


def _parse_iso(raw: str | None):  # type: ignore[return]
    if not raw:
        return None
    from datetime import datetime
    formats = [
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d",
    ]
    for fmt in formats:
        try:
            return datetime.strptime(raw[:25], fmt)
        except ValueError:
            continue
    return None
