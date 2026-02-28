"""Ollama analysis backend — local LLM, zero API costs, full privacy."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import httpx
import structlog

from harvest.analysis.base import ANALYSIS_SYSTEM, BaseAnalyser, build_prompt
from harvest.core.models import Analysis, Entity, KeyMoment

if TYPE_CHECKING:
    from harvest.core.config import AnalysisConfig
    from harvest.core.models import RawMedia, Transcript

log: structlog.BoundLogger = structlog.get_logger(__name__)


class OllamaAnalyser(BaseAnalyser):
    """Analyse content via local Ollama instance."""

    def __init__(self, cfg: "AnalysisConfig") -> None:
        self._cfg = cfg

    @property
    def model_name(self) -> str:
        return f"ollama/{self._cfg.model}"

    def is_available(self) -> bool:
        # We check availability dynamically at runtime, not at import time
        return True

    async def analyse(self, media: "RawMedia", transcript: "Transcript | None") -> Analysis:
        prompt = build_prompt(media, transcript)

        async with httpx.AsyncClient(
            base_url=self._cfg.ollama_host,
            timeout=120,
        ) as client:
            try:
                resp = await client.post(
                    "/api/chat",
                    json={
                        "model": self._cfg.model,
                        "messages": [
                            {"role": "system", "content": ANALYSIS_SYSTEM},
                            {"role": "user", "content": prompt},
                        ],
                        "stream": False,
                        "format": "json",
                        "options": {
                            "temperature": self._cfg.temperature,
                            "num_predict": self._cfg.max_tokens,
                        },
                    },
                )
                resp.raise_for_status()
            except httpx.ConnectError as exc:
                raise RuntimeError(
                    f"Ollama not running at {self._cfg.ollama_host}. "
                    "Start it with: ollama serve"
                ) from exc

        data = resp.json()
        raw_content = data.get("message", {}).get("content", "{}")
        usage = data.get("usage") or {}

        return self._parse_response(
            raw_content,
            prompt_tokens=usage.get("prompt_tokens", 0),
            completion_tokens=usage.get("completion_tokens", 0),
        )

    def _parse_response(
        self, raw: str, prompt_tokens: int, completion_tokens: int
    ) -> Analysis:
        try:
            parsed: dict[str, Any] = json.loads(raw)
        except json.JSONDecodeError:
            # Extract JSON from markdown code block if wrapped
            import re
            match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL)
            if match:
                parsed = json.loads(match.group(1))
            else:
                log.warning("analysis.parse_failed", raw=raw[:200])
                parsed = {}

        return Analysis(
            summary=parsed.get("summary", ""),
            key_points=parsed.get("key_points", [])[:7],
            key_moments=[
                KeyMoment(**m) for m in parsed.get("key_moments", [])[:5]
                if isinstance(m, dict)
            ],
            entities=[
                Entity(**e) for e in parsed.get("entities", [])[:15]
                if isinstance(e, dict) and "text" in e and "kind" in e
            ],
            topics=parsed.get("topics", [])[:8],
            sentiment=parsed.get("sentiment"),
            action_items=parsed.get("action_items", []),
            questions_raised=parsed.get("questions_raised", []),
            model_used=self.model_name,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )
