"""Integration-style tests for the pipeline orchestrator."""

from __future__ import annotations

import asyncio
import pytest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from harvest.core.models import ExtractionStatus, MediaKind, Platform, RawMedia


@pytest.fixture
def cfg(tmp_path):
    from harvest.core.config import (
        AnalysisConfig, CacheConfig, CobaltConfig,
        Config, ExtractorConfig, WhisperConfig,
    )
    return Config(
        whisper=WhisperConfig(model="base"),
        analysis=AnalysisConfig(enabled=False),
        cache=CacheConfig(enabled=True, directory=tmp_path / "cache", ttl_seconds=3600),
        extractor=ExtractorConfig(chain=["ytdlp", "cobalt", "html"]),
        output_dir=tmp_path / "output",
        keep_media=False,
        log_level="WARNING",
    )


@pytest.fixture
def mock_media():
    return RawMedia(
        url="https://www.youtube.com/watch?v=test",
        platform=Platform.YOUTUBE,
        kind=MediaKind.TEXT,  # no media_path → no transcription
        title="Test Video",
    )


class TestPipeline:
    @pytest.mark.asyncio
    async def test_successful_extraction(self, cfg, mock_media):
        from harvest.core.pipeline import Pipeline

        with patch("harvest.extractors.base.build_registry") as mock_registry_fn:
            mock_chain = AsyncMock()
            mock_chain.extract = AsyncMock(return_value=(mock_media, "ytdlp"))

            with patch("harvest.core.pipeline.ExtractorChain") as mock_chain_cls:
                mock_chain_cls.return_value = mock_chain

                with Pipeline(cfg) as pipeline:
                    pipeline._chain = mock_chain
                    result = await pipeline._process(
                        "https://www.youtube.com/watch?v=test",
                        transcribe=False,
                        analyse=False,
                        force=False,
                    )

        assert result.status == ExtractionStatus.DONE
        assert result.media is not None
        assert result.extractor_used == "ytdlp"

    @pytest.mark.asyncio
    async def test_failed_extraction_returns_failed_status(self, cfg):
        from harvest.core.pipeline import Pipeline
        from harvest.extractors.base import AllExtractorsFailed

        with Pipeline(cfg) as pipeline:
            mock_chain = AsyncMock()
            mock_chain.extract = AsyncMock(
                side_effect=AllExtractorsFailed("https://bad.url", Platform.UNKNOWN, [])
            )
            pipeline._chain = mock_chain

            result = await pipeline._process(
                "https://bad.url",
                transcribe=False,
                analyse=False,
                force=False,
            )

        assert result.status == ExtractionStatus.FAILED
        assert result.error is not None

    @pytest.mark.asyncio
    async def test_cache_hit_returns_cached_result(self, cfg, mock_media):
        from harvest.core.pipeline import Pipeline
        from harvest.core.models import HarvestResult

        cached = HarvestResult(
            url="https://www.youtube.com/watch?v=cached",
            status=ExtractionStatus.DONE,
            media=mock_media,
        )

        with Pipeline(cfg) as pipeline:
            pipeline._cache.set(cached)

            result = await pipeline._process(
                "https://www.youtube.com/watch?v=cached",
                transcribe=True,
                analyse=False,
                force=False,
            )

        assert result.cached is True
        assert result.status == ExtractionStatus.DONE

    @pytest.mark.asyncio
    async def test_force_flag_bypasses_cache(self, cfg, mock_media):
        from harvest.core.pipeline import Pipeline
        from harvest.core.models import HarvestResult

        cached = HarvestResult(
            url="https://www.youtube.com/watch?v=force",
            status=ExtractionStatus.DONE,
            media=mock_media,
        )

        with Pipeline(cfg) as pipeline:
            pipeline._cache.set(cached)

            mock_chain = AsyncMock()
            mock_chain.extract = AsyncMock(
                return_value=(mock_media, "ytdlp")
            )
            pipeline._chain = mock_chain

            result = await pipeline._process(
                "https://www.youtube.com/watch?v=force",
                transcribe=False,
                analyse=False,
                force=True,
            )

        # Should have called the chain, not returned from cache
        mock_chain.extract.assert_called_once()
        assert result.cached is False
