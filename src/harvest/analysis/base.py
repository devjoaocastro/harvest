"""Analysis base — shared prompt templates and the abstract interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from harvest.core.models import Analysis, RawMedia, Transcript

# ─── Prompt template ─────────────────────────────────────────────────────────

ANALYSIS_SYSTEM = """\
You are an expert content analyst. You extract structured, high-signal intelligence
from social media content. Be concise, precise, and objective. Avoid filler phrases.
"""

ANALYSIS_USER_TEMPLATE = """\
Analyse the following content and respond ONLY with a JSON object matching this schema:
{{
  "summary": "2-4 sentence overview",
  "key_points": ["point 1", "point 2", ...],         // up to 7 items
  "key_moments": [                                    // up to 5, only if timestamps available
    {{"timestamp_seconds": 42.0, "quote": "...", "significance": "..."}}
  ],
  "entities": [                                       // up to 15
    {{"text": "...", "kind": "PERSON|ORG|PRODUCT|PLACE|EVENT"}}
  ],
  "topics": ["topic1", ...],                          // up to 8 tags
  "sentiment": "positive|negative|neutral|mixed",
  "action_items": ["..."],                            // only if content implies tasks
  "questions_raised": ["..."]                         // open questions from the content
}}

---
TITLE: {title}
PLATFORM: {platform}
AUTHOR: {author}
PUBLISHED: {published}
DESCRIPTION: {description}

TRANSCRIPT:
{transcript}
"""


def build_prompt(media: "RawMedia", transcript: "Transcript | None") -> str:
    title = media.title or "Untitled"
    platform = media.platform.value
    author = media.author.name if media.author else "Unknown"
    published = str(media.published_at.date()) if media.published_at else "Unknown"
    description = (media.description or "")[:500]
    transcript_text = transcript.full_text[:8000] if transcript else "(no transcript)"

    return ANALYSIS_USER_TEMPLATE.format(
        title=title,
        platform=platform,
        author=author,
        published=published,
        description=description,
        transcript=transcript_text,
    )


# ─── Abstract analyser ────────────────────────────────────────────────────────


class BaseAnalyser(ABC):
    """Abstract LLM-backed content analyser."""

    @abstractmethod
    async def analyse(self, media: "RawMedia", transcript: "Transcript | None") -> "Analysis":
        """Return structured analysis for the given content."""
        ...

    @abstractmethod
    def is_available(self) -> bool:
        """True if backend deps and credentials are available."""
        ...

    @property
    @abstractmethod
    def model_name(self) -> str:
        ...
