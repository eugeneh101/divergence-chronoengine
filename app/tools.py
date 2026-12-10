"""Programmatic ADK function tools for Divergence ChronoEngine.

Every tool provides explicit parameter documentation, strict Pydantic schema
validation, and structured ToolErrorResponse dicts with actionable
`recovery_action` instructions so calling agents recover autonomously.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from google.adk.tools import ToolContext
from pydantic import ValidationError

from app.config import get_settings
from app.pii_redactor import get_pii_redactor
from app.schemas import NewsTopic, StoryBible, ToolErrorResponse

logger = logging.getLogger(__name__)


def _error_response(
    *,
    error_type: str,
    message: str,
    recovery_action: str,
    retryable: bool = True,
) -> dict[str, Any]:
    return ToolErrorResponse(
        error_type=error_type,
        message=message,
        recovery_action=recovery_action,
        retryable=retryable,
    ).model_dump()


def validate_and_curate_topics(
    raw_topics: list[dict[str, Any]],
    min_count: int = 4,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Validate, deduplicate, and PII-scrub candidate news topics into fictional seeds.

    Validates each raw topic dictionary against the `NewsTopic` Pydantic schema,
    removes duplicate headlines (case-insensitive), strips any accidental PII,
    and verifies that at least `min_count` unique topics are available for
    parallel seed generation.

    Args:
        raw_topics: List of candidate topic dictionaries. Each item must contain
            `topic_id` (str), `headline` (str, >= 5 chars), `category` (str),
            and `fictional_inspiration_seed` (str, >= 15 chars describing a
            purely fictionalized premise).
        min_count: Minimum number of valid, unique topics required. Must be
            between 4 and 10 (defaults to 4).

    Returns:
        On success: dict with `status="success"`, `validated_count`, `topics`
        (list of validated NewsTopic dicts), and `dropped_count`.
        On error: structured ToolErrorResponse dict containing `error_type`,
        `message`, and `recovery_action` telling the agent how to recover.
    """
    if not isinstance(min_count, int) or min_count < 4 or min_count > 10:
        return _error_response(
            error_type="invalid_min_count",
            message=f"min_count={min_count!r} is outside the supported range [4, 10].",
            recovery_action="Call validate_and_curate_topics again with min_count=4.",
        )

    if not isinstance(raw_topics, list) or len(raw_topics) == 0:
        return _error_response(
            error_type="empty_topic_batch",
            message="No candidate topics were supplied for curation.",
            recovery_action=(
                f"Call fetch_curated_fallback_trends(count={min_count}) to retrieve "
                "evergreen inspiration seeds, then call validate_and_curate_topics "
                "with the retrieved topics."
            ),
        )

    redactor = get_pii_redactor()
    valid_topics: list[dict[str, Any]] = []
    seen_headlines: set[str] = set()
    invalid_details: list[str] = []

    for idx, item in enumerate(raw_topics):
        if not isinstance(item, dict):
            invalid_details.append(f"item[{idx}] is not a JSON object")
            continue
        sanitized = redactor.redact_value(item)
        if not sanitized.get("topic_id"):
            sanitized["topic_id"] = f"topic_{idx + 1}"
        try:
            topic = NewsTopic.model_validate(sanitized)
        except ValidationError as exc:
            invalid_details.append(f"item[{idx}]: {exc.errors()[0]['msg']}")
            continue

        normalized_headline = topic.headline.strip().lower()
        if normalized_headline in seen_headlines:
            continue
        seen_headlines.add(normalized_headline)
        valid_topics.append(topic.model_dump())

    if len(valid_topics) < min_count:
        missing = min_count - len(valid_topics)
        existing_titles = [t["headline"] for t in valid_topics]
        return _error_response(
            error_type="insufficient_valid_topics",
            message=(
                f"Only {len(valid_topics)} unique valid topics passed validation "
                f"(needed at least {min_count}). Validation notes: "
                f"{'; '.join(invalid_details[:3]) or 'duplicates or sparse search output'}."
            ),
            recovery_action=(
                f"Call fetch_curated_fallback_trends(count={missing}, "
                f"exclude_titles={existing_titles!r}) to obtain {missing} additional "
                "seeds, merge them with the valid topics, and return all valid topics."
            ),
        )

    curated = valid_topics[:10]
    if tool_context is not None:
        tool_context.state["curated_topics"] = curated

    return {
        "status": "success",
        "validated_count": len(curated),
        "dropped_count": len(raw_topics) - len(valid_topics),
        "topics": curated,
    }


def fetch_curated_fallback_trends(
    count: int = 4,
    exclude_titles: list[str] | None = None,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Fetch curated evergreen world-event inspiration seeds when live search is sparse.

    Reads the local curated fallback catalog (`app/fallback_trends.json`) so
    story generation degrades gracefully if live web search returns too few
    usable topics or experiences a transient outage.

    Args:
        count: Number of fallback topics to retrieve. Must be an integer
            between 1 and 10 (defaults to 4).
        exclude_titles: Optional list of headlines already collected that
            should be excluded to prevent duplicate topics.

    Returns:
        On success: dict with `status="success"`, `count`, `source="curated_fallback"`,
        and `topics` (list of NewsTopic dicts).
        On error: structured ToolErrorResponse dict with `recovery_action`.
    """
    if not isinstance(count, int) or count < 1 or count > 10:
        return _error_response(
            error_type="invalid_count",
            message=f"Requested count={count!r} must be an integer between 1 and 10.",
            recovery_action="Retry fetch_curated_fallback_trends with count=4 (between 1 and 10).",
        )

    settings = get_settings()
    catalog_path: Path = settings.fallback_trends_path
    if tool_context is not None and "fallback_catalog_path" in tool_context.state:
        catalog_path = Path(tool_context.state["fallback_catalog_path"])

    try:
        raw_catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning(
            "Fallback trend catalog could not be loaded.",
            extra={"event_type": "fallback_catalog_error", "error": str(exc)},
        )
        return _error_response(
            error_type="fallback_catalog_unavailable",
            message="The curated fallback trend catalog could not be read.",
            recovery_action=(
                "Inform the user that trend feeds are temporarily unavailable "
                "and invite them to retry or supply an optional custom theme."
            ),
            retryable=False,
        )

    excluded = {t.strip().lower() for t in (exclude_titles or []) if isinstance(t, str)}
    candidates: list[dict[str, Any]] = []
    for item in raw_catalog:
        try:
            topic = NewsTopic.model_validate(item)
        except ValidationError:
            continue
        if topic.headline.strip().lower() in excluded:
            continue
        candidates.append(topic.model_dump())

    if len(candidates) < count:
        return _error_response(
            error_type="no_matching_fallback_trends",
            message=(
                f"Only {len(candidates)} fallback seeds remained after applying "
                f"exclude_titles (needed {count})."
            ),
            recovery_action=(
                f"Retry fetch_curated_fallback_trends(count={count}, exclude_titles=[]) "
                "to allow previously seen evergreen inspiration seeds."
            ),
        )

    selected = candidates[:count]
    if tool_context is not None:
        tool_context.state["used_fallback_trends"] = True

    return {
        "status": "success",
        "source": "curated_fallback",
        "count": len(selected),
        "topics": selected,
    }


def inspect_story_bible(tool_context: ToolContext) -> dict[str, Any]:
    """Read the current session's StoryBible and OpenLoopsLedger summary.

    Inspects session state to report protagonist, setting, genre trail, current
    act progress, and the exact open vs. resolved narrative loops.

    Returns:
        On success: dict with `status="success"`, `act_number`, `num_acts`,
        `story_bible`, `open_loop_ids`, and `resolved_loop_ids`.
        On error: structured ToolErrorResponse dict with `recovery_action`.
    """
    bible_data = tool_context.state.get("story_bible")
    if not bible_data:
        return _error_response(
            error_type="story_not_started",
            message="No StoryBible exists in the current session yet.",
            recovery_action="Start a new story before calling inspect_story_bible.",
        )

    try:
        bible = StoryBible.model_validate(bible_data)
    except ValidationError as exc:
        return _error_response(
            error_type="corrupted_story_bible",
            message=f"StoryBible failed schema validation: {exc.errors()[0]['msg']}.",
            recovery_action="Prompt the user to start a fresh story session.",
            retryable=False,
        )

    open_ids = [loop.loop_id for loop in bible.open_loops if loop.status != "resolved"]
    resolved_ids = [
        loop.loop_id for loop in bible.open_loops if loop.status == "resolved"
    ]
    return {
        "status": "success",
        "act_number": tool_context.state.get("act_number", 0),
        "num_acts": tool_context.state.get("num_acts", 4),
        "story_bible": bible.model_dump(),
        "open_loop_ids": open_ids,
        "resolved_loop_ids": resolved_ids,
    }
