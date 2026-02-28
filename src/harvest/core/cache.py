"""Content-addressable cache backed by diskcache.

Keys are derived from URL SHA-256 hashes — identical URLs never re-process.
Each entry stores the full HarvestResult as JSON.
TTL is configurable; the cache self-prunes on access.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import TYPE_CHECKING

import diskcache
import structlog

from harvest.core.models import HarvestResult

if TYPE_CHECKING:
    from harvest.core.config import CacheConfig

log: structlog.BoundLogger = structlog.get_logger(__name__)


def _url_key(url: str) -> str:
    """Deterministic cache key from any URL."""
    return f"harvest:v1:{hashlib.sha256(url.encode()).hexdigest()}"


class ResultCache:
    """Thread-safe, process-safe LRU cache for HarvestResult objects."""

    def __init__(self, cfg: CacheConfig) -> None:
        self._enabled = cfg.enabled
        self._ttl = cfg.ttl_seconds
        self._cache: diskcache.Cache | None = None

        if self._enabled:
            size_bytes = cfg.max_size_mb * 1024 * 1024
            self._cache = diskcache.Cache(
                directory=str(cfg.directory),
                size_limit=size_bytes,
                disk_min_file_size=0,
            )
            log.debug("cache.init", directory=str(cfg.directory), ttl=self._ttl)

    # ── public API ────────────────────────────────────────────────────────────

    def get(self, url: str) -> HarvestResult | None:
        """Return cached result or None if missing / expired."""
        if not self._enabled or self._cache is None:
            return None

        key = _url_key(url)
        raw = self._cache.get(key)
        if raw is None:
            log.debug("cache.miss", url=url)
            return None

        try:
            result = HarvestResult.model_validate_json(raw)
            log.debug("cache.hit", url=url)
            return result
        except Exception:
            log.warning("cache.corrupt", url=url)
            self._cache.delete(key)
            return None

    def set(self, result: HarvestResult) -> None:
        """Store a result. No-op if caching is disabled."""
        if not self._enabled or self._cache is None:
            return

        key = _url_key(result.url)
        payload = result.model_dump_json()
        self._cache.set(key, payload, expire=self._ttl)
        log.debug("cache.store", url=result.url, key=key)

    def invalidate(self, url: str) -> bool:
        """Delete a specific URL's cache entry. Returns True if existed."""
        if not self._enabled or self._cache is None:
            return False
        return bool(self._cache.delete(_url_key(url)))

    def clear(self) -> int:
        """Wipe the entire cache. Returns number of entries removed."""
        if not self._enabled or self._cache is None:
            return 0
        count = len(self._cache)
        self._cache.clear()
        log.info("cache.cleared", entries=count)
        return count

    def stats(self) -> dict[str, object]:
        """Return cache volume statistics."""
        if not self._enabled or self._cache is None:
            return {"enabled": False}
        return {
            "enabled": True,
            "entries": len(self._cache),
            "size_mb": round(self._cache.volume() / 1024 / 1024, 2),
            "directory": str(self._cache.directory),
        }

    def close(self) -> None:
        if self._cache is not None:
            self._cache.close()

    # ── context manager ───────────────────────────────────────────────────────

    def __enter__(self) -> ResultCache:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
