"""Configuration — zero-friction defaults with full override capability.

Resolution order (highest wins):
  1. CLI flags
  2. Environment variables (HARVEST_*)
  3. ~/.config/harvest/config.toml
  4. Built-in defaults
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated, Literal

import tomllib
from platformdirs import user_cache_dir, user_config_dir, user_data_dir
from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


_CONFIG_FILE = Path(user_config_dir("harvest")) / "config.toml"


class WhisperConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="HARVEST_WHISPER_")

    model: str = "base"
    """Model size: tiny / base / small / medium / large-v3"""

    device: Literal["auto", "cpu", "cuda", "mps"] = "auto"
    """Compute device — 'auto' picks CUDA > MPS > CPU."""

    compute_type: Literal["auto", "float16", "float32", "int8"] = "auto"
    """Quantization — 'auto' picks best for device."""

    language: str | None = None
    """Force language (BCP 47). None = auto-detect."""

    beam_size: int = 5
    diarize: bool = False
    """Speaker diarization (requires pyannote.audio)."""

    @field_validator("model")
    @classmethod
    def _validate_model(cls, v: str) -> str:
        valid = {"tiny", "base", "small", "medium", "large", "large-v2", "large-v3", "turbo"}
        # also allow distil-* variants
        if v not in valid and not v.startswith("distil-"):
            msg = f"Unknown Whisper model '{v}'. Valid: {valid}"
            raise ValueError(msg)
        return v


class AnalysisConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="HARVEST_ANALYSIS_")

    enabled: bool = False
    """Analysis is opt-in — never surprises users with API calls."""

    provider: Literal["ollama", "anthropic", "openai"] = "ollama"
    model: str = "llama3.2"

    # API keys — loaded from env automatically
    anthropic_api_key: str | None = Field(None, alias="ANTHROPIC_API_KEY")
    openai_api_key: str | None = Field(None, alias="OPENAI_API_KEY")

    ollama_host: str = "http://localhost:11434"
    max_tokens: int = 2048
    temperature: float = 0.3

    model_config = SettingsConfigDict(
        env_prefix="HARVEST_ANALYSIS_",
        populate_by_name=True,
    )


class CobaltConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="HARVEST_COBALT_")

    api_url: str = "https://api.cobalt.tools"
    timeout_seconds: int = 30
    enabled: bool = True


class ExtractorConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="HARVEST_EXTRACTOR_")

    # Ordered list of extractor IDs to try
    chain: list[str] = ["ytdlp", "cobalt", "html"]

    # yt-dlp specific
    ytdlp_format: str = "bestaudio/best"
    ytdlp_cookies_file: Path | None = None
    ytdlp_rate_limit: str | None = None  # e.g. "1M"

    # circuit breaker
    cb_failure_threshold: int = 3
    """Number of consecutive failures before opening the circuit."""
    cb_recovery_timeout: int = 60
    """Seconds before testing a tripped extractor again."""


class CacheConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="HARVEST_CACHE_")

    enabled: bool = True
    directory: Path = Path(user_cache_dir("harvest"))
    ttl_seconds: int = 60 * 60 * 24 * 7  # 1 week
    max_size_mb: int = 2048


class Config(BaseSettings):
    """Root configuration object. Merges TOML file + env vars."""

    model_config = SettingsConfigDict(
        env_prefix="HARVEST_",
        env_nested_delimiter="__",
        case_sensitive=False,
    )

    # sub-configs
    whisper: WhisperConfig = Field(default_factory=WhisperConfig)
    analysis: AnalysisConfig = Field(default_factory=AnalysisConfig)
    cobalt: CobaltConfig = Field(default_factory=CobaltConfig)
    extractor: ExtractorConfig = Field(default_factory=ExtractorConfig)
    cache: CacheConfig = Field(default_factory=CacheConfig)

    # general
    output_dir: Path = Path(user_data_dir("harvest")) / "output"
    concurrency: int = 4
    """Max simultaneous URL extractions."""
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "WARNING"
    keep_media: bool = False
    """Keep downloaded audio/video files after processing."""

    @model_validator(mode="after")
    def _ensure_dirs(self) -> Config:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.cache.directory.mkdir(parents=True, exist_ok=True)
        return self


def load_config(config_file: Path | None = None) -> Config:
    """Load config from TOML file (if exists) then apply env overrides."""
    path = config_file or _CONFIG_FILE
    toml_data: dict = {}

    if path.exists():
        with path.open("rb") as f:
            toml_data = tomllib.load(f)

    return Config(**toml_data)


def config_path() -> Path:
    return _CONFIG_FILE
