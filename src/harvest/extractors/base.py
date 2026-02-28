"""Extractor base class, registry, and circuit breaker.

Architecture:
  - Every extractor is a subclass of BaseExtractor
  - ExtractorRegistry holds ordered instances
  - CircuitBreaker wraps each extractor — after N failures it trips open,
    preventing further calls until the recovery window expires
  - ExtractorChain iterates the registry in order, respecting circuit state
"""

from __future__ import annotations

import asyncio
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, ClassVar

import structlog

from harvest.core.models import Platform, RawMedia

if TYPE_CHECKING:
    from harvest.core.config import ExtractorConfig

log: structlog.BoundLogger = structlog.get_logger(__name__)

# Platform detection patterns: URL fragments → Platform
_PLATFORM_PATTERNS: list[tuple[str, Platform]] = [
    ("youtube.com", Platform.YOUTUBE),
    ("youtu.be", Platform.YOUTUBE),
    ("twitter.com", Platform.TWITTER),
    ("x.com", Platform.TWITTER),
    ("instagram.com", Platform.INSTAGRAM),
    ("tiktok.com", Platform.TIKTOK),
    ("reddit.com", Platform.REDDIT),
    ("linkedin.com", Platform.LINKEDIN),
    ("facebook.com", Platform.FACEBOOK),
    ("fb.watch", Platform.FACEBOOK),
    ("twitch.tv", Platform.TWITCH),
    ("vimeo.com", Platform.VIMEO),
]


def detect_platform(url: str) -> Platform:
    """Infer platform from URL without making any network call."""
    url_lower = url.lower()
    for fragment, platform in _PLATFORM_PATTERNS:
        if fragment in url_lower:
            return platform
    return Platform.UNKNOWN


# ─── Circuit breaker ──────────────────────────────────────────────────────────


class CircuitState(StrEnum):
    CLOSED = "closed"    # healthy — requests flow through
    OPEN = "open"        # tripped — requests fail fast
    HALF_OPEN = "half_open"  # testing — one probe request allowed


@dataclass
class CircuitBreaker:
    """Per-extractor circuit breaker — prevents cascade failures."""

    name: str
    failure_threshold: int = 3
    recovery_timeout: float = 60.0

    _state: CircuitState = field(default=CircuitState.CLOSED, init=False)
    _failures: int = field(default=0, init=False)
    _last_failure_time: float = field(default=0.0, init=False)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False)

    @property
    def state(self) -> CircuitState:
        if self._state == CircuitState.OPEN:
            elapsed = time.monotonic() - self._last_failure_time
            if elapsed >= self.recovery_timeout:
                return CircuitState.HALF_OPEN
        return self._state

    @property
    def is_available(self) -> bool:
        return self.state != CircuitState.OPEN

    async def record_success(self) -> None:
        async with self._lock:
            self._failures = 0
            self._state = CircuitState.CLOSED
            log.debug("circuit.success", extractor=self.name)

    async def record_failure(self, error: Exception) -> None:
        async with self._lock:
            self._failures += 1
            self._last_failure_time = time.monotonic()
            if self._failures >= self.failure_threshold:
                self._state = CircuitState.OPEN
                log.warning(
                    "circuit.tripped",
                    extractor=self.name,
                    failures=self._failures,
                    recovery_in=self.recovery_timeout,
                )
            else:
                log.debug(
                    "circuit.failure",
                    extractor=self.name,
                    failures=self._failures,
                    error=str(error),
                )


class CircuitOpenError(Exception):
    """Raised when an extractor's circuit is open."""

    def __init__(self, name: str) -> None:
        super().__init__(f"Circuit open for extractor '{name}' — skipping")
        self.extractor_name = name


# ─── Base extractor ───────────────────────────────────────────────────────────


class BaseExtractor(ABC):
    """Abstract base for all content extractors.

    Subclasses implement `_extract` and declare their `id`.
    The base class handles circuit breaking, logging, and timing.
    """

    id: ClassVar[str]  # unique identifier used in the extractor chain config
    supported_platforms: ClassVar[frozenset[Platform]] = frozenset(Platform)

    def __init__(self, circuit: CircuitBreaker) -> None:
        self._circuit = circuit
        self._log = structlog.get_logger(__name__).bind(extractor=self.id)

    # ── public ────────────────────────────────────────────────────────────────

    def supports(self, platform: Platform) -> bool:
        return platform in self.supported_platforms

    async def extract(self, url: str, platform: Platform) -> RawMedia:
        """Extract media metadata + download artifact for a URL.

        Wraps `_extract` with circuit breaker logic.
        Raises CircuitOpenError or ExtractionError on failure.
        """
        if not self._circuit.is_available:
            raise CircuitOpenError(self.id)

        t0 = time.perf_counter()
        try:
            result = await self._extract(url, platform)
            await self._circuit.record_success()
            elapsed = time.perf_counter() - t0
            self._log.info("extract.ok", url=url, elapsed=f"{elapsed:.2f}s")
            return result
        except CircuitOpenError:
            raise
        except Exception as exc:
            elapsed = time.perf_counter() - t0
            self._log.warning("extract.fail", url=url, error=str(exc), elapsed=f"{elapsed:.2f}s")
            await self._circuit.record_failure(exc)
            raise ExtractionError(self.id, url, exc) from exc

    # ── abstract ──────────────────────────────────────────────────────────────

    @abstractmethod
    async def _extract(self, url: str, platform: Platform) -> RawMedia:
        """Platform-specific extraction logic."""
        ...

    @abstractmethod
    def is_available(self) -> bool:
        """Return False if required deps are missing (e.g. yt-dlp not installed)."""
        ...


class ExtractionError(Exception):
    """Extraction failed in a specific extractor."""

    def __init__(self, extractor_id: str, url: str, cause: Exception) -> None:
        super().__init__(f"[{extractor_id}] failed on {url}: {cause}")
        self.extractor_id = extractor_id
        self.url = url
        self.cause = cause


# ─── Registry ─────────────────────────────────────────────────────────────────


class ExtractorRegistry:
    """Ordered registry of extractors.

    Iterates in configured priority order.
    Skips extractors whose circuit is open or that don't support the platform.
    """

    def __init__(self) -> None:
        self._extractors: dict[str, BaseExtractor] = {}
        self._order: list[str] = []

    def register(self, extractor: BaseExtractor) -> None:
        self._extractors[extractor.id] = extractor
        if extractor.id not in self._order:
            self._order.append(extractor.id)

    def configure_order(self, order: list[str]) -> None:
        """Override iteration order from config."""
        self._order = [eid for eid in order if eid in self._extractors]
        # append any registered but not in config (safety net)
        for eid in self._extractors:
            if eid not in self._order:
                self._order.append(eid)

    def available_for(self, platform: Platform) -> list[BaseExtractor]:
        """Return extractors that can handle this platform, in priority order."""
        return [
            self._extractors[eid]
            for eid in self._order
            if eid in self._extractors
            and self._extractors[eid].supports(platform)
            and self._extractors[eid].is_available()
            and self._extractors[eid]._circuit.is_available
        ]

    def __iter__(self):  # type: ignore[override]
        return (self._extractors[eid] for eid in self._order if eid in self._extractors)


# ─── Chain ────────────────────────────────────────────────────────────────────


class ExtractorChain:
    """Tries extractors in sequence until one succeeds or all fail."""

    def __init__(self, registry: ExtractorRegistry) -> None:
        self._registry = registry

    async def extract(self, url: str, *, download: bool = True) -> tuple[RawMedia, str]:
        """Returns (media, extractor_id_used). Raises AllExtractorsFailed if none work."""
        platform = detect_platform(url)
        candidates = self._registry.available_for(platform)

        if not candidates:
            raise AllExtractorsFailed(url, platform, [])

        errors: list[tuple[str, Exception]] = []
        for extractor in candidates:
            try:
                # Pass download kwarg only to extractors that support it (ytdlp)
                import inspect
                sig = inspect.signature(extractor.extract)
                if "download" in sig.parameters:
                    media = await extractor.extract(url, platform, download=download)
                else:
                    media = await extractor.extract(url, platform)
                return media, extractor.id
            except (ExtractionError, CircuitOpenError) as exc:
                errors.append((extractor.id, exc))
                log.debug("chain.next", url=url, failed=extractor.id)
                continue

        raise AllExtractorsFailed(url, platform, errors)


class AllExtractorsFailed(Exception):
    """All extractors in the chain failed for a URL."""

    def __init__(
        self,
        url: str,
        platform: Platform,
        errors: list[tuple[str, Exception]],
    ) -> None:
        details = "; ".join(f"{eid}: {e}" for eid, e in errors)
        super().__init__(f"All extractors failed for {url} ({platform}): {details}")
        self.url = url
        self.platform = platform
        self.errors = errors


# ─── Factory ──────────────────────────────────────────────────────────────────


def build_registry(cfg: ExtractorConfig) -> ExtractorRegistry:
    """Instantiate and configure all extractors from config."""
    from harvest.extractors.cobalt import CobaltExtractor
    from harvest.extractors.html import HtmlExtractor
    from harvest.extractors.ytdlp import YtDlpExtractor

    registry = ExtractorRegistry()

    def _cb(name: str) -> CircuitBreaker:
        return CircuitBreaker(
            name=name,
            failure_threshold=cfg.cb_failure_threshold,
            recovery_timeout=cfg.cb_recovery_timeout,
        )

    registry.register(YtDlpExtractor(circuit=_cb("ytdlp"), cfg=cfg))
    if cfg.enabled if hasattr(cfg, "enabled") else True:
        registry.register(CobaltExtractor(circuit=_cb("cobalt")))
    registry.register(HtmlExtractor(circuit=_cb("html")))

    registry.configure_order(cfg.chain)
    return registry
