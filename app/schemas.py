"""Strict Pydantic v2 schemas for Divergence ChronoEngine.

Used for structured LLM outputs, ADK Workflow state validation, tool error
recovery contracts, and frontend API payloads.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ToolErrorResponse(BaseModel):
    """Standard error envelope with actionable LLM recovery instructions."""

    status: Literal["error"] = "error"
    error_type: str = Field(..., description="Machine-readable error category.")
    message: str = Field(
        ..., description="Human-readable explanation of what went wrong."
    )
    recovery_action: str = Field(
        ...,
        description="Explicit step the calling agent should take to recover autonomously.",
    )
    retryable: bool = Field(
        default=True,
        description="Whether retrying or calling an alternate tool can resolve the error.",
    )


class NewsTopic(BaseModel):
    """A single real-world news spark translated into a fictional inspiration seed."""

    topic_id: str = Field(..., description="Short unique identifier, e.g. 'topic_1'.")
    headline: str = Field(
        ..., min_length=5, description="Short real-world trend headline."
    )
    category: str = Field(
        ...,
        description="Broad topic domain such as tech, science, economy, or culture.",
    )
    fictional_inspiration_seed: str = Field(
        default="",
        description=(
            "Optional fictionalized premise inspired by this trend; if omitted, "
            "SeedWriter invents the fictional angle directly from the news summary."
        ),
    )


class CuratedTopicsOutput(BaseModel):
    """Validated set of fictionalized news sparks ready for seed generation."""

    topics: list[NewsTopic] = Field(
        ...,
        min_length=4,
        max_length=10,
        description="At least 4 distinct curated fictionalization seeds.",
    )
    used_fallback: bool = Field(
        default=False,
        description="True when fallback trends were used to supplement live search.",
    )
    source_summary: str = Field(
        default="live_google_search",
        description="Summary of where the topics came from.",
    )


class OpenLoop(BaseModel):
    """Tracks a concrete narrative mystery, conflict, or promise that must resolve."""

    loop_id: str = Field(..., description="Short identifier such as 'loop_1'.")
    description: str = Field(
        ...,
        min_length=8,
        description="Concrete unresolved question, threat, or narrative goal.",
    )
    introduced_act: int = Field(..., ge=1, le=5)
    status: Literal["open", "resolved"] = "open"
    resolution_note: str | None = Field(
        default=None,
        description="How this loop was explicitly closed in prose.",
    )


class ChapterSummary(BaseModel):
    """A completed chapter that the player chose and read."""

    act_number: int = Field(..., ge=1, le=5)
    phase_name: str
    genre: str
    headline: str
    chapter_text: str


class StoryBible(BaseModel):
    """Compact continuity state preserved across turns and history compaction."""

    protagonist: str = Field(..., description="Invented protagonist name and role.")
    setting: str = Field(..., description="Primary fictionalized setting.")
    news_spark: str = Field(
        ...,
        description="Brief description of the real-world trend that inspired Act I.",
    )
    optional_story_seed: str | None = Field(
        default=None,
        max_length=200,
        description="Optional player-supplied story seed cue that anchors the storyline.",
    )
    tone_blend: str = Field(
        default="", description="Running tonal blend across genres visited so far."
    )
    chekhovs_guns: list[str] = Field(
        default_factory=list,
        description="Concrete planted details, props, or clues to pay off by the finale.",
    )
    open_loops: list[OpenLoop] = Field(
        default_factory=list,
        description="All narrative threads opened and resolved across the story.",
    )
    genre_trail: list[str] = Field(
        default_factory=list,
        description="Ordered list of genres chosen by the player.",
    )
    chapters: list[ChapterSummary] = Field(
        default_factory=list,
        description="Ordered chapters selected by the player so far.",
    )

    @property
    def unresolved_loops(self) -> list[OpenLoop]:
        """Return all open loops not yet marked resolved."""
        return [loop for loop in self.open_loops if loop.status != "resolved"]


class SeedGenerationTask(BaseModel):
    """Input payload for one parallel SeedWriter worker."""

    option_id: str
    genre: str
    topic: NewsTopic
    num_acts: int = Field(default=4, ge=3, le=5)
    optional_story_seed: str | None = Field(default=None, max_length=200)
    past_genre_trails: list[str] = Field(default_factory=list)


class BranchGenerationTask(BaseModel):
    """Input payload for one parallel BranchWriter or FinaleBranchWorkflow worker."""

    option_id: str
    genre: str
    target_act: int = Field(..., ge=2, le=5)
    num_acts: int = Field(..., ge=3, le=5)
    phase_name: str
    allow_new_loops: bool
    max_new_loops: int = Field(default=1, ge=0, le=2)
    word_budget: int = Field(default=175, ge=100, le=300)
    story_bible: StoryBible


class LoopResolution(BaseModel):
    """Explicit explanation of how a single open loop was closed."""

    loop_id: str = Field(..., description="The resolved open loop's loop_id.")
    note: str = Field(..., description="Brief note explaining how it closed in prose.")


class StoryBranchOption(BaseModel):
    """One complete (headline + prose) story branch generated in parallel."""

    option_id: str = Field(..., description="Option slot ID ('opt_1' .. 'opt_4').")
    genre: str = Field(..., description="Genre lens applied to this branch.")
    headline: str = Field(
        ...,
        min_length=6,
        max_length=140,
        description="Punchy, clickable headline shown to the player before reveal.",
    )
    chapter_text: str = Field(
        ...,
        min_length=60,
        description="Complete prose segment for this beat.",
    )
    protagonist: str = Field(
        default="",
        description="Protagonist name and role (required on Act 1, optional later).",
    )
    setting: str = Field(
        default="",
        description="Setting description (required on Act 1, optional later).",
    )
    news_spark: str = Field(
        default="",
        description="Real-world inspiration note (required on Act 1).",
    )
    chekhovs_guns: list[str] = Field(
        default_factory=list,
        description="Concrete objects/clues planted in this segment.",
    )
    new_loops: list[OpenLoop] = Field(
        default_factory=list,
        description="New narrative loops opened in this segment (empty on Act N-1/N).",
    )
    resolved_loop_ids: list[str] = Field(
        default_factory=list,
        description="Loop IDs explicitly resolved in this chapter's prose.",
    )
    resolution_notes: list[LoopResolution] = Field(
        default_factory=list,
        description="List of resolved loop explanations (loop_id + note).",
    )
    used_chekhovs_gun: str | None = Field(
        default=None,
        description="Planted clue/object paid off in this segment, if any.",
    )
    reality_callback_epilogue: str | None = Field(
        default=None,
        description="Short 2-sentence 'Reality Spark vs. Your Timeline' note on the finale.",
    )


class HeadlineCard(BaseModel):
    """Public headline option exposed to the UI (hides full prose until clicked)."""

    option_id: str
    genre: str
    headline: str
    is_finale: bool = False
    news_spark: str | None = None


class TurnRequest(BaseModel):
    """Normalized turn command accepted by the Workflow root router."""

    action: Literal["start", "choose", "status"]
    num_acts: int = Field(default=4, ge=3, le=5)
    option_id: str | None = None
    optional_story_seed: str | None = Field(default=None, max_length=200)


class GameTurnPayload(BaseModel):
    """Structured JSON turn response emitted for the UI and API callers."""

    phase: Literal[
        "awaiting_seed_choice",
        "awaiting_branch_choice",
        "awaiting_finale_choice",
        "completed",
        "blocked",
        "idle",
    ]
    act_number: int = 0
    num_acts: int = 4
    message: str = ""
    headline_choices: list[HeadlineCard] = Field(default_factory=list)
    story_so_far: list[ChapterSummary] = Field(default_factory=list)
    story_bible: StoryBible | None = None
    epilogue: str | None = None
    roads_not_taken: list[HeadlineCard] = Field(default_factory=list)
    guardrail_notice: str | None = None
    open_loops_total: int = 0
    open_loops_resolved: int = 0
