"""Cobalt.tools extractor — public API, no auth required.

cobalt is an open-source media downloader that handles platforms yt-dlp
sometimes struggles with (e.g. Instagram Reels, Twitter videos, TikTok).

API docs: https://github.com/imputnet/cobalt
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from typing import ClassVar

import httpx
import structlog

from harvest.core.models import Author, MediaKind, Platform, RawMedia
from harvest.extractors.base import BaseExtractor, CircuitBreaker, ExtractionError

log: structlog.BoundLogger = structlog.get_logger(__name__)

_COBALT_API = "https://api.cobalt.tools"
_HEADERS = {
    "Accept": "application/json",
    "Content-Type": "application/json",
    "User-Agent": "harvest/0.1.0 (https://github.com/devjoaocastro/harvest)",
}

# cobalt supports a subset of platforms
_SUPPORTED = frozenset(
    {
        Platform.YOUTUBE,
        Platform.TWITTER,
        Platform.INSTAGRAM,
        Platform.TIKTOK,
        Platform.VIMEO,
        Platform.REDDIT,
    }
)


class CobaltExtractor(BaseExtractor):
    """Fallback extractor using the public cobalt.tools API."""

    id: ClassVar[str] = "cobalt"
    supported_platforms: ClassVar[frozenset[Platform]] = _SUPPORTED

    def __init__(self, circuit: CircuitBreaker, api_url: str = _COBALT_API) -> None:
        super().__init__(circuit)
        self._api_url = api_url.rstrip("/")

    def is_available(self) -> bool:
        try:
            import httpx  # noqa: F401
            return True
        except ImportError:
            return False

    async def _extract(self, url: str, platform: Platform) -> RawMedia:
        async with httpx.AsyncClient(
            timeout=30,
            headers=_HEADERS,
            follow_redirects=True,
        ) as client:
            # Step 1: resolve download URL
            download_url, filename = await self._resolve(client, url)

            # Step 2: download to temp file
            media_path = await self._download(client, download_url, filename)

        return RawMedia(
            url=url,
            platform=platform,
            kind=MediaKind.VIDEO,  # cobalt primarily handles video
            media_path=media_path,
            extra={"download_url": download_url, "cobalt_filename": filename},
        )

    async def _resolve(self, client: httpx.AsyncClient, url: str) -> tuple[str, str]:
        """Ask cobalt API for a direct download URL."""
        payload = {
            "url": url,
            "downloadMode": "auto",
            "audioFormat": "mp3",
            "videoBitrate": "360",
        }
        try:
            resp = await client.post(f"{self._api_url}/", json=payload)
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise ExtractionError(
                self.id, url, Exception(f"cobalt API {exc.response.status_code}")
            ) from exc
        except httpx.RequestError as exc:
            raise ExtractionError(self.id, url, exc) from exc

        data = resp.json()
        status = data.get("status", "")

        if status == "error":
            raise ExtractionError(
                self.id, url, Exception(f"cobalt error: {data.get('error', {}).get('code')}")
            )
        if status == "picker":
            # multi-item (e.g. Instagram carousel) — take first
            items = data.get("picker", [])
            if not items:
                raise ExtractionError(self.id, url, Exception("cobalt: picker returned no items"))
            return items[0]["url"], items[0].get("filename", "media.mp4")

        download_url = data.get("url")
        filename = data.get("filename", "media.mp4")
        if not download_url:
            raise ExtractionError(self.id, url, Exception("cobalt: no download URL in response"))

        return download_url, filename

    @staticmethod
    async def _download(client: httpx.AsyncClient, url: str, filename: str) -> Path:
        """Stream-download to a temp file — memory-efficient for large videos."""
        tmp = Path(tempfile.mkdtemp(prefix="harvest_cobalt_")) / filename
        try:
            async with client.stream("GET", url) as resp:
                resp.raise_for_status()
                with tmp.open("wb") as f:
                    async for chunk in resp.aiter_bytes(chunk_size=65536):
                        f.write(chunk)
        except Exception as exc:
            raise ExtractionError("cobalt", url, exc) from exc
        return tmp
