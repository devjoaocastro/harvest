"""yt-dlp extractor — supports 1000+ platforms out of the box.

Uses yt-dlp as a Python library (not subprocess) for speed and direct
access to structured metadata. Downloads best available audio only
to minimize disk I/O and speed up transcription.
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

import structlog
import yt_dlp
from yt_dlp.utils import DownloadError, ExtractorError

from harvest.core.models import (
    Author,
    Chapter,
    Engagement,
    MediaKind,
    Platform,
    RawMedia,
)
from harvest.extractors.base import BaseExtractor, CircuitBreaker, ExtractionError

if TYPE_CHECKING:
    from harvest.core.config import ExtractorConfig

log: structlog.BoundLogger = structlog.get_logger(__name__)


class YtDlpExtractor(BaseExtractor):
    """Primary extractor using yt-dlp's Python API."""

    id: ClassVar[str] = "ytdlp"

    def __init__(self, circuit: CircuitBreaker, cfg: ExtractorConfig) -> None:
        super().__init__(circuit)
        self._cfg = cfg

    def is_available(self) -> bool:
        try:
            import yt_dlp  # noqa: F401
            return True
        except ImportError:
            return False

    # ── extraction ────────────────────────────────────────────────────────────

    async def extract(self, url: str, platform: Platform, *, download: bool = True) -> RawMedia:
        """Override base to support download=False for metadata-only mode."""
        if not self._circuit.is_available:
            from harvest.extractors.base import CircuitOpenError
            raise CircuitOpenError(self.id)
        import time
        t0 = time.perf_counter()
        try:
            result = await self._extract(url, platform, download=download)
            await self._circuit.record_success()
            self._log.info("extract.ok", url=url, elapsed=f"{time.perf_counter()-t0:.2f}s")
            return result
        except Exception as exc:
            await self._circuit.record_failure(exc)
            from harvest.extractors.base import ExtractionError
            raise ExtractionError(self.id, url, exc) from exc

    async def _extract(self, url: str, platform: Platform, *, download: bool = True) -> RawMedia:  # type: ignore[override]
        return await asyncio.get_event_loop().run_in_executor(
            None, self._extract_sync, url, platform, download
        )

    def _extract_sync(self, url: str, platform: Platform, download: bool = True) -> RawMedia:
        # Step 1 — fetch metadata only (no download)
        meta = self._fetch_metadata(url)

        # Step 2 — determine media kind
        kind = self._infer_kind(meta)

        # Step 3 — download audio only if caller requests it
        media_path: Path | None = None
        if download and kind in (MediaKind.VIDEO, MediaKind.AUDIO):
            media_path = self._download_audio(url)

        return RawMedia(
            url=url,
            platform=platform,
            kind=kind,
            title=meta.get("title"),
            description=self._truncate(meta.get("description"), 2000),
            author=self._parse_author(meta),
            published_at=self._parse_date(meta.get("upload_date")),
            duration_seconds=meta.get("duration"),
            language=meta.get("language"),
            tags=list(meta.get("tags") or [])[:50],
            chapters=self._parse_chapters(meta.get("chapters")),
            engagement=self._parse_engagement(meta),
            thumbnail_url=meta.get("thumbnail"),
            media_path=media_path,
            extra={
                "extractor": meta.get("extractor", ""),
                "extractor_key": meta.get("extractor_key", ""),
                "webpage_url": meta.get("webpage_url", url),
                "view_count": meta.get("view_count"),
                "like_count": meta.get("like_count"),
            },
        )

    # ── yt-dlp calls ─────────────────────────────────────────────────────────

    def _fetch_metadata(self, url: str) -> dict[str, Any]:
        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "extract_flat": False,
        }
        if self._cfg.ytdlp_cookies_file:
            opts["cookiefile"] = str(self._cfg.ytdlp_cookies_file)

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
                return ydl.sanitize_info(info) if info else {}
        except (DownloadError, ExtractorError) as exc:
            raise ExtractionError(self.id, url, exc) from exc

    def _download_audio(self, url: str) -> Path:
        # We download to a temp dir; caller owns cleanup
        tmp_dir = Path(tempfile.mkdtemp(prefix="harvest_"))
        output_template = str(tmp_dir / "%(id)s.%(ext)s")

        opts: dict[str, Any] = {
            "format": "bestaudio/best",
            "outtmpl": output_template,
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "postprocessors": [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "128",
                }
            ],
        }
        if self._cfg.ytdlp_cookies_file:
            opts["cookiefile"] = str(self._cfg.ytdlp_cookies_file)
        if self._cfg.ytdlp_rate_limit:
            opts["ratelimit"] = self._cfg.ytdlp_rate_limit

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([url])
        except DownloadError as exc:
            raise ExtractionError(self.id, url, exc) from exc

        # Find the downloaded file
        files = list(tmp_dir.glob("*"))
        if not files:
            raise ExtractionError(self.id, url, FileNotFoundError("yt-dlp produced no output"))
        # prefer .mp3, fallback to first found
        mp3s = [f for f in files if f.suffix == ".mp3"]
        return mp3s[0] if mp3s else files[0]

    # ── helpers ───────────────────────────────────────────────────────────────

    @staticmethod
    def _infer_kind(meta: dict[str, Any]) -> MediaKind:
        vtype = (meta.get("_type") or "").lower()
        ext = (meta.get("ext") or "").lower()
        acodec = meta.get("acodec") or ""
        vcodec = meta.get("vcodec") or ""

        if vtype == "playlist":
            return MediaKind.MIXED
        if ext in ("mp3", "m4a", "ogg", "flac", "wav", "opus") or (
            acodec and vcodec in ("none", "")
        ):
            return MediaKind.AUDIO
        if ext in ("jpg", "jpeg", "png", "gif", "webp"):
            return MediaKind.IMAGE
        return MediaKind.VIDEO

    @staticmethod
    def _parse_author(meta: dict[str, Any]) -> Author | None:
        name = meta.get("uploader") or meta.get("channel") or meta.get("creator")
        if not name:
            return None
        return Author(
            name=name,
            username=meta.get("uploader_id") or meta.get("channel_id"),
            url=meta.get("uploader_url") or meta.get("channel_url"),
            follower_count=meta.get("channel_follower_count"),
        )

    @staticmethod
    def _parse_date(upload_date: str | None):  # type: ignore[return]
        if not upload_date or len(upload_date) != 8:
            return None
        try:
            from datetime import datetime
            return datetime.strptime(upload_date, "%Y%m%d")
        except ValueError:
            return None

    @staticmethod
    def _parse_chapters(raw: list[dict] | None) -> list[Chapter]:
        if not raw:
            return []
        chapters = []
        for ch in raw:
            try:
                chapters.append(
                    Chapter(
                        title=ch.get("title", "Untitled"),
                        start_seconds=float(ch.get("start_time", 0)),
                        end_seconds=float(ch.get("end_time", 0)),
                    )
                )
            except Exception:
                continue
        return chapters

    @staticmethod
    def _parse_engagement(meta: dict[str, Any]) -> Engagement | None:
        e = Engagement(
            views=meta.get("view_count"),
            likes=meta.get("like_count"),
            comments=meta.get("comment_count"),
        )
        if all(v is None for v in [e.views, e.likes, e.comments]):
            return None
        return e

    @staticmethod
    def _truncate(text: str | None, max_len: int) -> str | None:
        if text is None:
            return None
        return text[:max_len] if len(text) > max_len else text
