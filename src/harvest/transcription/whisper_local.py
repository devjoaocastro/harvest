"""Local Whisper transcription via faster-whisper.

faster-whisper runs Whisper models through CTranslate2 — 2-4x faster than
OpenAI's original implementation with the same accuracy, lower memory usage,
and full offline operation (no API key needed).

Device selection:
  - Apple Silicon (MPS):  float16, ~2x realtime on M1
  - NVIDIA GPU (CUDA):    float16, ~6x realtime
  - CPU:                  int8,    ~0.5x realtime
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import TYPE_CHECKING

import structlog

from harvest.core.models import Transcript, TranscriptSegment
from harvest.transcription.base import BaseTranscriber, TranscriptionUnavailableError

if TYPE_CHECKING:
    from harvest.core.config import WhisperConfig

log: structlog.BoundLogger = structlog.get_logger(__name__)


def _resolve_device_and_compute(
    device: str, compute_type: str
) -> tuple[str, str]:
    """Resolve 'auto' device/compute to concrete values."""
    if device != "auto":
        resolved_device = device
    else:
        # Try CUDA > MPS > CPU
        try:
            import torch
            if torch.cuda.is_available():
                resolved_device = "cuda"
            elif torch.backends.mps.is_available():
                resolved_device = "cpu"  # faster-whisper doesn't support MPS directly
            else:
                resolved_device = "cpu"
        except ImportError:
            resolved_device = "cpu"

    if compute_type != "auto":
        return resolved_device, compute_type

    # Auto-pick quantization for device
    if resolved_device == "cuda":
        return resolved_device, "float16"
    return resolved_device, "int8"


class LocalWhisperTranscriber(BaseTranscriber):
    """Offline transcription using faster-whisper."""

    def __init__(self, cfg: "WhisperConfig") -> None:
        self._cfg = cfg
        self._model = None  # lazy-load — don't load on import
        self._device, self._compute_type = _resolve_device_and_compute(
            cfg.device, cfg.compute_type
        )

    def is_available(self) -> bool:
        try:
            import faster_whisper  # noqa: F401
            return True
        except ImportError:
            return False

    @property
    def model_name(self) -> str:
        return f"whisper-{self._cfg.model} ({self._device}/{self._compute_type})"

    async def transcribe(self, audio_path: Path) -> Transcript:
        """Transcribe using faster-whisper (runs in thread pool)."""
        if not self.is_available():
            raise TranscriptionUnavailableError(
                "faster-whisper not installed. Run: pip install faster-whisper"
            )
        return await asyncio.get_event_loop().run_in_executor(
            None, self._transcribe_sync, audio_path
        )

    def _transcribe_sync(self, audio_path: Path) -> Transcript:
        from faster_whisper import WhisperModel

        # Lazy-load model — first transcription pays the load cost
        if self._model is None:
            log.info(
                "whisper.loading",
                model=self._cfg.model,
                device=self._device,
                compute_type=self._compute_type,
            )
            self._model = WhisperModel(
                model_size_or_path=self._cfg.model,
                device=self._device,
                compute_type=self._compute_type,
            )

        t0 = time.perf_counter()
        log.info("whisper.start", path=str(audio_path))

        transcribe_kwargs: dict = {
            "audio": str(audio_path),
            "beam_size": self._cfg.beam_size,
        }
        if self._cfg.language:
            transcribe_kwargs["language"] = self._cfg.language

        segments_iter, info = self._model.transcribe(**transcribe_kwargs)

        segments: list[TranscriptSegment] = []
        for seg in segments_iter:
            segments.append(
                TranscriptSegment(
                    start=round(seg.start, 3),
                    end=round(seg.end, 3),
                    text=seg.text,
                    confidence=round(seg.avg_logprob, 4) if hasattr(seg, "avg_logprob") else None,
                )
            )

        elapsed = time.perf_counter() - t0
        log.info(
            "whisper.done",
            segments=len(segments),
            language=info.language,
            elapsed=f"{elapsed:.2f}s",
        )

        return Transcript(
            language=info.language,
            language_probability=round(info.language_probability, 4),
            segments=segments,
            duration_seconds=round(info.duration, 3) if hasattr(info, "duration") else 0.0,
            model_used=self.model_name,
            processing_seconds=round(elapsed, 3),
        )
