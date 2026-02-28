"""Transcription base — defines the interface every backend must implement."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from harvest.core.config import WhisperConfig
    from harvest.core.models import Transcript


class BaseTranscriber(ABC):
    """Abstract transcription backend."""

    @abstractmethod
    async def transcribe(self, audio_path: Path) -> "Transcript":
        """Transcribe an audio/video file and return a structured Transcript."""
        ...

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if this backend's dependencies are installed."""
        ...

    @property
    @abstractmethod
    def model_name(self) -> str:
        """Human-readable identifier for the model in use."""
        ...


class TranscriptionUnavailableError(Exception):
    """Raised when no transcription backend is available."""
