"""Claude (Anthropic) analysis backend — highest quality reasoning."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

import structlog

from harvest.analysis.base import ANALYSIS_SYSTEM, BaseAnalyser, build_prompt
from harvest.core.models import Analysis, Entity, KeyMoment

if TYPE_CHECKING:
    from harvest.core.config import AnalysisConfig
    from harvest.core.models import RawMedia, Transcript

log: structlog.BoundLogger = structlog.get_logger(__name__)


class ClaudeAnalyser(BaseAnalyser):
    """Analyse content via Anthropic Claude API."""

    def __init__(self, cfg: "AnalysisConfig") -> None:
        self._cfg = cfg

    @property
    def model_name(self) -> str:
        return f"anthropic/{self._cfg.model}"

    def is_available(self) -> bool:
        try:
            import anthropic  # noqa: F401
            return bool(self._cfg.anthropic_api_key)
        except ImportError:
            return False

    async def analyse(self, media: "RawMedia", transcript: "Transcript | None") -> Analysis:
        import anthropic

        prompt = build_prompt(media, transcript)
        client = anthropic.AsyncAnthropic(api_key=self._cfg.anthropic_api_key)

        response = await client.messages.create(
            model=self._cfg.model,
            max_tokens=self._cfg.max_tokens,
            system=ANALYSIS_SYSTEM,
            messages=[{"role": "user", "content": prompt}],
            temperature=self._cfg.temperature,
        )

        raw = response.content[0].text if response.content else "{}"
        return self._parse_response(
            raw,
            prompt_tokens=response.usage.input_tokens,
            completion_tokens=response.usage.output_tokens,
        )

    def _parse_response(
        self, raw: str, prompt_tokens: int, completion_tokens: int
    ) -> Analysis:
        try:
            parsed: dict[str, Any] = json.loads(raw)
        except json.JSONDecodeError:
            match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL)
            parsed = json.loads(match.group(1)) if match else {}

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
