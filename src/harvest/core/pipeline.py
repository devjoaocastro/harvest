"""Async pipeline orchestrator — the heart of Harvest.

Flow per URL:
  1. Cache check → return immediately if hit
  2. Extract  → ExtractorChain (yt-dlp → cobalt → html)
  3. Transcribe → LocalWhisperTranscriber (if media has audio/video)
  4. Analyse   → optional LLM analysis
  5. Cache set → persist result
  6. Cleanup   → delete temp files (unless keep_media=True)

Multiple URLs run concurrently (bounded by config.concurrency semaphore).
Results stream back via AsyncGenerator as they complete — callers get
partial results without waiting for the entire batch.
"""

from __future__ import annotations

import asyncio
import shutil
import time
from collections.abc import AsyncGenerator
from datetime import datetime
from typing import TYPE_CHECKING

import structlog

from harvest.core.models import (
    ExtractionStatus,
    HarvestBatch,
    HarvestResult,
    MediaKind,
)
from harvest.extractors.base import AllExtractorsFailed, ExtractorChain, build_registry
from harvest.transcription.whisper_local import LocalWhisperTranscriber

if TYPE_CHECKING:
    from harvest.core.cache import ResultCache
    from harvest.core.config import Config
    from harvest.core.models import RawMedia

log: structlog.BoundLogger = structlog.get_logger(__name__)


class Pipeline:
    """Wires together extraction, transcription, analysis, and caching."""

    def __init__(self, cfg: "Config") -> None:
        self._cfg = cfg
        self._cache: ResultCache | None = None
        self._chain: ExtractorChain | None = None
        self._transcriber: LocalWhisperTranscriber | None = None
        self._analyser = None

    # ── lifecycle ─────────────────────────────────────────────────────────────

    def setup(self) -> None:
        """Initialize all components. Call once before processing."""
        from harvest.core.cache import ResultCache

        self._cache = ResultCache(self._cfg.cache)
        registry = build_registry(self._cfg.extractor)
        self._chain = ExtractorChain(registry)

        if self._cfg.whisper:
            self._transcriber = LocalWhisperTranscriber(self._cfg.whisper)

        if self._cfg.analysis.enabled:
            self._analyser = _build_analyser(self._cfg.analysis)

        log.info("pipeline.ready", concurrency=self._cfg.concurrency)

    def teardown(self) -> None:
        """Close resources."""
        if self._cache:
            self._cache.close()

    # ── main API ──────────────────────────────────────────────────────────────

    async def run_stream(
        self,
        urls: list[str],
        *,
        transcribe: bool = True,
        analyse: bool = False,
        force: bool = False,
    ) -> AsyncGenerator[HarvestResult, None]:
        """Process URLs concurrently, yielding results as they complete."""
        semaphore = asyncio.Semaphore(self._cfg.concurrency)

        async def process_one(url: str) -> HarvestResult:
            async with semaphore:
                return await self._process(
                    url, transcribe=transcribe, analyse=analyse, force=force
                )

        tasks = [asyncio.create_task(process_one(url)) for url in urls]
        for coro in asyncio.as_completed(tasks):
            yield await coro

    async def run_batch(
        self,
        urls: list[str],
        *,
        transcribe: bool = True,
        analyse: bool = False,
        force: bool = False,
    ) -> HarvestBatch:
        """Process all URLs and return a collected HarvestBatch."""
        t0 = time.monotonic()
        results: list[HarvestResult] = []
        async for result in self.run_stream(
            urls, transcribe=transcribe, analyse=analyse, force=force
        ):
            results.append(result)
        return HarvestBatch.from_results(results, elapsed=time.monotonic() - t0)

    # ── context manager ───────────────────────────────────────────────────────

    def __enter__(self) -> Pipeline:
        self.setup()
        return self

    def __exit__(self, *_: object) -> None:
        self.teardown()

    # ── internal ──────────────────────────────────────────────────────────────

    async def _process(
        self, url: str, *, transcribe: bool, analyse: bool, force: bool
    ) -> HarvestResult:
        result = HarvestResult(url=url, status=ExtractionStatus.PENDING)

        # ── cache lookup ─────────────────────────────────────────────────────
        if not force and self._cache:
            cached = self._cache.get(url)
            if cached:
                cached.cached = True
                return cached

        # ── extract ──────────────────────────────────────────────────────────
        result.status = ExtractionStatus.EXTRACTING
        try:
            assert self._chain is not None
            # Only download media file if transcription will be needed
            media, extractor_id = await self._chain.extract(url, download=transcribe)
            result.media = media
            result.extractor_used = extractor_id
        except AllExtractorsFailed as exc:
            result.status = ExtractionStatus.FAILED
            result.error = str(exc)
            result.finished_at = datetime.utcnow()
            log.error("pipeline.extract_failed", url=url, error=str(exc))
            return result
        except Exception as exc:
            result.status = ExtractionStatus.FAILED
            result.error = f"Unexpected extraction error: {exc}"
            result.finished_at = datetime.utcnow()
            log.exception("pipeline.unexpected", url=url)
            return result

        # ── transcribe ───────────────────────────────────────────────────────
        if transcribe and result.media and result.media.media_path:
            result.status = ExtractionStatus.TRANSCRIBING
            try:
                assert self._transcriber is not None
                result.transcript = await self._transcriber.transcribe(
                    result.media.media_path
                )
            except Exception as exc:
                log.warning("pipeline.transcribe_failed", url=url, error=str(exc))
                # Non-fatal — we still return metadata
            finally:
                if not self._cfg.keep_media and result.media.media_path:
                    _cleanup(result.media.media_path)

        # ── analyse ──────────────────────────────────────────────────────────
        if analyse and self._analyser and result.media:
            result.status = ExtractionStatus.ANALYZING
            try:
                result.analysis = await self._analyser.analyse(
                    result.media, result.transcript
                )
            except Exception as exc:
                log.warning("pipeline.analyse_failed", url=url, error=str(exc))

        # ── finalise ─────────────────────────────────────────────────────────
        result.status = ExtractionStatus.DONE
        result.finished_at = datetime.utcnow()

        if self._cache:
            self._cache.set(result)

        log.info(
            "pipeline.done",
            url=url,
            extractor=result.extractor_used,
            has_transcript=result.transcript is not None,
            has_analysis=result.analysis is not None,
            elapsed=result.elapsed_seconds,
        )
        return result


# ─── helpers ──────────────────────────────────────────────────────────────────


def _build_analyser(cfg: object) -> object:
    """Instantiate the configured analysis backend."""
    from harvest.core.config import AnalysisConfig
    assert isinstance(cfg, AnalysisConfig)

    if cfg.provider == "anthropic":
        from harvest.analysis.claude import ClaudeAnalyser
        return ClaudeAnalyser(cfg)
    if cfg.provider == "openai":
        from harvest.analysis.openai import OpenAIAnalyser  # type: ignore[import]
        return OpenAIAnalyser(cfg)
    # default: ollama
    from harvest.analysis.ollama import OllamaAnalyser
    return OllamaAnalyser(cfg)


def _cleanup(path: object) -> None:
    """Best-effort cleanup of downloaded temp files."""
    from pathlib import Path
    if not isinstance(path, Path):
        return
    try:
        if path.is_file():
            path.unlink()
            # also remove parent temp dir if empty
            parent = path.parent
            if parent.name.startswith("harvest_") and not any(parent.iterdir()):
                parent.rmdir()
    except Exception:
        pass
