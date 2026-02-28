"""Shared test fixtures."""

from __future__ import annotations

import pytest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock


@pytest.fixture
def sample_youtube_url() -> str:
    return "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


@pytest.fixture
def sample_twitter_url() -> str:
    return "https://x.com/user/status/1234567890"


@pytest.fixture
def sample_tiktok_url() -> str:
    return "https://www.tiktok.com/@user/video/1234567890"


@pytest.fixture
def mock_raw_media():
    from harvest.core.models import Author, Engagement, MediaKind, Platform, RawMedia
    return RawMedia(
        url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        platform=Platform.YOUTUBE,
        kind=MediaKind.VIDEO,
        title="Rick Astley - Never Gonna Give You Up",
        description="The classic.",
        author=Author(name="Rick Astley", username="RickAstleyVEVO"),
        duration_seconds=212.0,
        language="en",
        engagement=Engagement(views=1_400_000_000, likes=15_000_000),
    )


@pytest.fixture
def mock_transcript():
    from harvest.core.models import Transcript, TranscriptSegment
    return Transcript(
        language="en",
        language_probability=0.99,
        segments=[
            TranscriptSegment(start=0.0, end=3.5, text="Never gonna give you up"),
            TranscriptSegment(start=3.5, end=7.0, text="Never gonna let you down"),
        ],
        duration_seconds=212.0,
        model_used="whisper-base (cpu/int8)",
        processing_seconds=8.3,
    )
