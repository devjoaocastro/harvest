"""Tests for domain models."""

from __future__ import annotations

import pytest
from datetime import datetime
from harvest.core.models import (
    Author, Engagement, HarvestBatch, HarvestResult,
    ExtractionStatus, MediaKind, Platform, RawMedia,
    Transcript, TranscriptSegment,
)


class TestRawMedia:
    def test_url_hash_is_deterministic(self):
        m1 = RawMedia(url="https://example.com", platform=Platform.UNKNOWN, kind=MediaKind.TEXT)
        m2 = RawMedia(url="https://example.com", platform=Platform.UNKNOWN, kind=MediaKind.TEXT)
        assert m1.url_hash == m2.url_hash

    def test_different_urls_have_different_hashes(self):
        m1 = RawMedia(url="https://a.com", platform=Platform.UNKNOWN, kind=MediaKind.TEXT)
        m2 = RawMedia(url="https://b.com", platform=Platform.UNKNOWN, kind=MediaKind.TEXT)
        assert m1.url_hash != m2.url_hash

    def test_url_hash_length(self):
        m = RawMedia(url="https://example.com", platform=Platform.UNKNOWN, kind=MediaKind.TEXT)
        assert len(m.url_hash) == 16


class TestTranscript:
    def test_full_text_joins_segments(self, mock_transcript):
        assert "Never gonna give you up" in mock_transcript.full_text
        assert "Never gonna let you down" in mock_transcript.full_text

    def test_word_count(self, mock_transcript):
        assert mock_transcript.word_count > 0


class TestHarvestResult:
    def test_serialization_roundtrip(self, mock_raw_media, mock_transcript):
        result = HarvestResult(
            url=mock_raw_media.url,
            status=ExtractionStatus.DONE,
            media=mock_raw_media,
            transcript=mock_transcript,
        )
        json_str = result.model_dump_json()
        restored = HarvestResult.model_validate_json(json_str)
        assert restored.url == result.url
        assert restored.transcript.full_text == result.transcript.full_text

    def test_elapsed_seconds(self):
        result = HarvestResult(url="https://example.com", status=ExtractionStatus.DONE)
        result.finished_at = datetime.utcnow()
        assert result.elapsed_seconds is not None
        assert result.elapsed_seconds >= 0

    def test_to_markdown_contains_title(self, mock_raw_media):
        result = HarvestResult(
            url=mock_raw_media.url,
            status=ExtractionStatus.DONE,
            media=mock_raw_media,
        )
        md = result.to_markdown()
        assert "Rick Astley" in md


class TestHarvestBatch:
    def test_from_results_counts(self, mock_raw_media):
        results = [
            HarvestResult(url="https://a.com", status=ExtractionStatus.DONE, media=mock_raw_media),
            HarvestResult(url="https://b.com", status=ExtractionStatus.FAILED, error="oops"),
        ]
        batch = HarvestBatch.from_results(results, elapsed=1.5)
        assert batch.total == 2
        assert batch.succeeded == 1
        assert batch.failed == 1
        assert batch.total_seconds == 1.5
