"""Domain models — the single source of truth for every data shape in Harvest."""

from __future__ import annotations

import hashlib
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID, uuid4

from pydantic import AnyHttpUrl, BaseModel, Field, computed_field, model_validator


# ─── Enumerations ─────────────────────────────────────────────────────────────


class Platform(StrEnum):
    YOUTUBE = "youtube"
    TWITTER = "twitter"
    INSTAGRAM = "instagram"
    TIKTOK = "tiktok"
    REDDIT = "reddit"
    LINKEDIN = "linkedin"
    FACEBOOK = "facebook"
    TWITCH = "twitch"
    VIMEO = "vimeo"
    UNKNOWN = "unknown"


class MediaKind(StrEnum):
    VIDEO = "video"
    AUDIO = "audio"
    IMAGE = "image"
    TEXT = "text"
    THREAD = "thread"
    MIXED = "mixed"


class OutputFormat(StrEnum):
    JSON = "json"
    MARKDOWN = "markdown"
    TEXT = "text"
    NDJSON = "ndjson"  # newline-delimited JSON — perfect for piping


class ExtractionStatus(StrEnum):
    PENDING = "pending"
    EXTRACTING = "extracting"
    TRANSCRIBING = "transcribing"
    ANALYZING = "analyzing"
    DONE = "done"
    FAILED = "failed"
    CACHED = "cached"


# ─── Metadata models ──────────────────────────────────────────────────────────


class Author(BaseModel):
    """Content creator metadata."""

    name: str
    username: str | None = None
    url: AnyHttpUrl | None = None
    verified: bool = False
    follower_count: int | None = None


class Engagement(BaseModel):
    """Platform engagement metrics — all optional, platforms expose different signals."""

    views: int | None = None
    likes: int | None = None
    comments: int | None = None
    shares: int | None = None
    reposts: int | None = None
    bookmarks: int | None = None


class Chapter(BaseModel):
    """A named section within a video — YouTube chapters, etc."""

    title: str
    start_seconds: float
    end_seconds: float


# ─── Raw extraction result ────────────────────────────────────────────────────


class RawMedia(BaseModel):
    """Raw downloaded artifact before transcription or analysis."""

    id: UUID = Field(default_factory=uuid4)
    url: str
    platform: Platform
    kind: MediaKind
    title: str | None = None
    description: str | None = None
    author: Author | None = None
    published_at: datetime | None = None
    duration_seconds: float | None = None
    language: str | None = None  # BCP 47
    tags: list[str] = Field(default_factory=list)
    chapters: list[Chapter] = Field(default_factory=list)
    engagement: Engagement | None = None
    thumbnail_url: str | None = None
    # local paths — populated after download
    media_path: Path | None = None
    extra: dict[str, Any] = Field(default_factory=dict)

    @computed_field  # type: ignore[misc]
    @property
    def url_hash(self) -> str:
        """Content-addressable ID derived from the URL — used for caching."""
        return hashlib.sha256(self.url.encode()).hexdigest()[:16]


# ─── Transcription ────────────────────────────────────────────────────────────


class TranscriptSegment(BaseModel):
    """Single timestamped segment from Whisper."""

    start: float
    end: float
    text: str
    speaker: str | None = None  # populated by diarization if enabled
    confidence: float | None = None


class Transcript(BaseModel):
    """Full transcription result with rich segment data."""

    language: str
    language_probability: float
    segments: list[TranscriptSegment]
    duration_seconds: float
    model_used: str
    processing_seconds: float

    @computed_field  # type: ignore[misc]
    @property
    def full_text(self) -> str:
        return " ".join(seg.text.strip() for seg in self.segments)

    @computed_field  # type: ignore[misc]
    @property
    def word_count(self) -> int:
        return len(self.full_text.split())


# ─── Analysis ─────────────────────────────────────────────────────────────────


class Entity(BaseModel):
    """Named entity extracted from content."""

    text: str
    kind: str  # PERSON, ORG, PRODUCT, PLACE, EVENT, ...
    count: int = 1


class KeyMoment(BaseModel):
    """A highlight or key moment in the content."""

    timestamp_seconds: float | None = None
    quote: str
    significance: str


class Analysis(BaseModel):
    """Semantic analysis layer — optional, requires LLM."""

    summary: str
    key_points: list[str] = Field(default_factory=list)
    key_moments: list[KeyMoment] = Field(default_factory=list)
    entities: list[Entity] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    sentiment: str | None = None  # positive / negative / neutral / mixed
    action_items: list[str] = Field(default_factory=list)
    questions_raised: list[str] = Field(default_factory=list)
    model_used: str
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @computed_field  # type: ignore[misc]
    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


# ─── Final harvest result ─────────────────────────────────────────────────────


class HarvestResult(BaseModel):
    """The complete, enriched result for a single URL."""

    id: UUID = Field(default_factory=uuid4)
    url: str
    status: ExtractionStatus = ExtractionStatus.PENDING
    media: RawMedia | None = None
    transcript: Transcript | None = None
    analysis: Analysis | None = None
    error: str | None = None
    started_at: datetime = Field(default_factory=datetime.utcnow)
    finished_at: datetime | None = None
    extractor_used: str | None = None
    cached: bool = False

    @computed_field  # type: ignore[misc]
    @property
    def elapsed_seconds(self) -> float | None:
        if self.finished_at is None:
            return None
        return (self.finished_at - self.started_at).total_seconds()

    @model_validator(mode="after")
    def _set_finished_on_terminal_state(self) -> HarvestResult:
        if self.status in (ExtractionStatus.DONE, ExtractionStatus.FAILED):
            if self.finished_at is None:
                object.__setattr__(self, "finished_at", datetime.utcnow())
        return self

    def to_markdown(self) -> str:
        """Render as human-readable Markdown."""
        lines: list[str] = []

        title = self.media.title if self.media else self.url
        lines.append(f"# {title}\n")
        lines.append(f"**URL**: {self.url}")

        if self.media:
            m = self.media
            if m.author:
                lines.append(f"**Author**: {m.author.name}")
            if m.published_at:
                lines.append(f"**Published**: {m.published_at.strftime('%Y-%m-%d')}")
            if m.duration_seconds:
                mins, secs = divmod(int(m.duration_seconds), 60)
                lines.append(f"**Duration**: {mins}:{secs:02d}")
            if m.description:
                lines.append(f"\n> {m.description[:300]}{'...' if len(m.description) > 300 else ''}")

        if self.analysis:
            a = self.analysis
            lines.append("\n## Summary\n")
            lines.append(a.summary)

            if a.key_points:
                lines.append("\n## Key Points\n")
                lines.extend(f"- {p}" for p in a.key_points)

            if a.entities:
                lines.append("\n## Entities Mentioned\n")
                for e in sorted(a.entities, key=lambda x: x.count, reverse=True)[:10]:
                    lines.append(f"- **{e.text}** ({e.kind})")

            if a.topics:
                lines.append(f"\n**Topics**: {', '.join(a.topics)}")

            if a.action_items:
                lines.append("\n## Action Items\n")
                lines.extend(f"- [ ] {item}" for item in a.action_items)

        if self.transcript:
            lines.append("\n## Transcript\n")
            lines.append(f"*Language: {self.transcript.language} "
                         f"({self.transcript.language_probability:.0%} confidence)*\n")
            lines.append(self.transcript.full_text)

        return "\n".join(lines)


# ─── Batch result ─────────────────────────────────────────────────────────────


class HarvestBatch(BaseModel):
    """Result of harvesting multiple URLs."""

    results: list[HarvestResult]
    total: int
    succeeded: int
    failed: int
    cached: int
    total_seconds: float

    @classmethod
    def from_results(cls, results: list[HarvestResult], elapsed: float) -> HarvestBatch:
        return cls(
            results=results,
            total=len(results),
            succeeded=sum(1 for r in results if r.status == ExtractionStatus.DONE),
            failed=sum(1 for r in results if r.status == ExtractionStatus.FAILED),
            cached=sum(1 for r in results if r.cached),
            total_seconds=elapsed,
        )
