"""Tests for extractor system — circuit breaker, registry, platform detection."""

from __future__ import annotations

import asyncio
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from harvest.extractors.base import (
    CircuitBreaker,
    CircuitState,
    CircuitOpenError,
    ExtractorChain,
    ExtractorRegistry,
    detect_platform,
    AllExtractorsFailed,
)
from harvest.core.models import MediaKind, Platform, RawMedia


# ─── Platform detection ───────────────────────────────────────────────────────

@pytest.mark.parametrize("url, expected", [
    ("https://www.youtube.com/watch?v=abc", Platform.YOUTUBE),
    ("https://youtu.be/abc", Platform.YOUTUBE),
    ("https://x.com/user/status/123", Platform.TWITTER),
    ("https://twitter.com/user/status/123", Platform.TWITTER),
    ("https://www.instagram.com/reel/abc", Platform.INSTAGRAM),
    ("https://www.tiktok.com/@user/video/123", Platform.TIKTOK),
    ("https://www.reddit.com/r/python/comments/abc", Platform.REDDIT),
    ("https://www.linkedin.com/posts/abc", Platform.LINKEDIN),
    ("https://unknown.example.com/video", Platform.UNKNOWN),
])
def test_detect_platform(url: str, expected: Platform) -> None:
    assert detect_platform(url) == expected


# ─── Circuit breaker ─────────────────────────────────────────────────────────

class TestCircuitBreaker:
    @pytest.fixture
    def cb(self) -> CircuitBreaker:
        return CircuitBreaker(name="test", failure_threshold=3, recovery_timeout=60)

    def test_initial_state_is_closed(self, cb):
        assert cb.state == CircuitState.CLOSED
        assert cb.is_available is True

    @pytest.mark.asyncio
    async def test_trips_after_threshold_failures(self, cb):
        exc = Exception("network error")
        for _ in range(3):
            await cb.record_failure(exc)
        assert cb.state == CircuitState.OPEN
        assert cb.is_available is False

    @pytest.mark.asyncio
    async def test_resets_on_success(self, cb):
        await cb.record_failure(Exception("fail"))
        await cb.record_success()
        assert cb.state == CircuitState.CLOSED
        assert cb._failures == 0

    @pytest.mark.asyncio
    async def test_half_open_after_recovery_timeout(self, cb):
        import time
        exc = Exception("fail")
        for _ in range(3):
            await cb.record_failure(exc)
        # Fake that enough time has passed
        cb._last_failure_time = time.monotonic() - 61
        assert cb.state == CircuitState.HALF_OPEN


# ─── Registry ─────────────────────────────────────────────────────────────────

class TestExtractorRegistry:
    def _make_extractor(self, eid: str, available: bool = True):
        from harvest.extractors.base import BaseExtractor
        cb = CircuitBreaker(name=eid)

        class FakeExtractor(BaseExtractor):
            id = eid
            async def _extract(self, url, platform): ...
            def is_available(self): return available

        return FakeExtractor(circuit=cb)

    def test_register_and_iterate(self):
        registry = ExtractorRegistry()
        e1 = self._make_extractor("a")
        e2 = self._make_extractor("b")
        registry.register(e1)
        registry.register(e2)
        ids = [e.id for e in registry]
        assert ids == ["a", "b"]

    def test_configure_order(self):
        registry = ExtractorRegistry()
        registry.register(self._make_extractor("a"))
        registry.register(self._make_extractor("b"))
        registry.configure_order(["b", "a"])
        ids = [e.id for e in registry]
        assert ids == ["b", "a"]

    def test_unavailable_extractor_excluded(self):
        registry = ExtractorRegistry()
        registry.register(self._make_extractor("a", available=False))
        registry.register(self._make_extractor("b", available=True))
        available = registry.available_for(Platform.UNKNOWN)
        assert len(available) == 1
        assert available[0].id == "b"
