"""Unit tests for deterministic narrative pacing, genre sampling, and StoryBible logic."""

from __future__ import annotations

import random

import pytest
from google import genai
from google.genai._transformers import t_schema

from app.config import get_settings
from app.schemas import (
    LoopResolution,
    NewsTopic,
    OpenLoop,
    StoryBranchOption,
)
from app.story_logic import (
    apply_selected_branch,
    build_branch_tasks,
    parse_research_topics,
    parse_turn_request,
    phase_spec_for_act,
    sample_genres,
    sample_seed_tasks,
)


def _make_option(
    option_id: str,
    genre: str,
    headline: str,
    *,
    new_loops: list[OpenLoop] | None = None,
    resolved_loop_ids: list[str] | None = None,
) -> StoryBranchOption:
    return StoryBranchOption(
        option_id=option_id,
        genre=genre,
        headline=headline,
        chapter_text="A vivid fictional chapter unfolds across the misty skyline " * 4,
        protagonist="Nadia Vane, junior transit archivist",
        setting="Port Veridian",
        news_spark="Automated transit beacons",
        chekhovs_guns=["brass metro token"],
        new_loops=new_loops or [],
        resolved_loop_ids=resolved_loop_ids or [],
        resolution_notes=[
            LoopResolution(loop_id=lid, note=f"Closed {lid} cleanly.")
            for lid in (resolved_loop_ids or [])
        ],
        reality_callback_epilogue="Real trend met a wildly divergent ending.",
    )


@pytest.mark.parametrize(
    ("num_acts", "expected_phases"),
    [
        (3, ["INCITING_DIVERGENCE", "ESCALATION_PIVOT", "FINALE_RESOLUTION"]),
        (
            4,
            [
                "INCITING_DIVERGENCE",
                "ESCALATION_PIVOT",
                "CRISIS_CONVERGENCE",
                "FINALE_RESOLUTION",
            ],
        ),
        (
            5,
            [
                "INCITING_DIVERGENCE",
                "ESCALATION_PIVOT",
                "ESCALATION_PIVOT",
                "CRISIS_CONVERGENCE",
                "FINALE_RESOLUTION",
            ],
        ),
    ],
)
def test_phase_spec_for_configurable_num_acts(
    num_acts: int, expected_phases: list[str]
) -> None:
    actual = [
        phase_spec_for_act(act, num_acts).phase_name for act in range(1, num_acts + 1)
    ]
    assert actual == expected_phases

    # Act N-1 on >=4 acts must forbid new open loops.
    if num_acts >= 4:
        penultimate = phase_spec_for_act(num_acts - 1, num_acts)
        assert penultimate.allow_new_loops is False
        assert penultimate.max_new_loops == 0

    finale = phase_spec_for_act(num_acts, num_acts)
    assert finale.is_finale is True
    assert finale.allow_new_loops is False


def test_sample_genres_distinct_and_avoids_immediate_repeat() -> None:
    configured = get_settings().genres
    rng = random.Random(42)
    for _ in range(25):
        picked = sample_genres(count=4, exclude_immediate="Noir Mystery", rng=rng)
        assert len(picked) == 4
        assert len(set(picked)) == 4
        assert "Noir Mystery" not in picked
        assert all(g in configured for g in picked)


def test_sample_seed_tasks_pairs_four_topics_and_genres() -> None:
    topics = [
        NewsTopic(
            topic_id=f"t_{i}",
            headline=f"Headline number {i} shakes markets",
            category="tech",
            fictional_inspiration_seed=f"A purely fictional premise for item number {i}.",
        )
        for i in range(6)
    ]
    tasks = sample_seed_tasks(topics, num_acts=4, rng=random.Random(7))
    assert len(tasks) == 4
    assert [t.option_id for t in tasks] == ["opt_1", "opt_2", "opt_3", "opt_4"]
    assert len({t.genre for t in tasks}) == 4
    assert len({t.topic.topic_id for t in tasks}) == 4


def test_apply_selected_branch_enforces_open_loop_invariants() -> None:
    act1 = _make_option(
        "opt_1",
        "Noir Mystery",
        "The Clockwork Ferry Vanishes at Dusk",
        new_loops=[
            OpenLoop(
                loop_id="loop_1",
                description="Who reprogrammed the harbor ferry beacon?",
                introduced_act=1,
            ),
            OpenLoop(
                loop_id="loop_2",
                description="Why does the brass token hum near foghorns?",
                introduced_act=1,
            ),
        ],
    )
    bible = apply_selected_branch(None, act1, act_number=1, num_acts=4)
    assert len(bible.open_loops) == 2
    assert bible.genre_trail == ["Noir Mystery"]

    # Act 2 (ESCALATION_PIVOT) caps new loops at 1 even if model returns 2.
    act2 = _make_option(
        "opt_2",
        "Workplace Comedy",
        "HR Audits the Phantom Ferry Crew",
        new_loops=[
            OpenLoop(
                loop_id="loop_3",
                description="What is hidden inside Payroll Folder 9?",
                introduced_act=2,
            ),
            OpenLoop(
                loop_id="loop_extra",
                description="Should be trimmed by max_new_loops=1 rule.",
                introduced_act=2,
            ),
        ],
    )
    bible = apply_selected_branch(bible, act2, act_number=2, num_acts=4)
    assert len(bible.open_loops) == 3

    # Act 3 (CRISIS_CONVERGENCE on 4-act arc) allows ZERO new loops.
    act3 = _make_option(
        "opt_3",
        "Cosmic Horror",
        "The Lighthouse Broadcasts Tomorrow's Tides",
        new_loops=[
            OpenLoop(
                loop_id="loop_forbidden",
                description="Must never be added on penultimate beat.",
                introduced_act=3,
            )
        ],
        resolved_loop_ids=["loop_3"],
    )
    bible = apply_selected_branch(bible, act3, act_number=3, num_acts=4)
    assert len(bible.open_loops) == 3
    assert [l.loop_id for l in bible.unresolved_loops] == ["loop_1", "loop_2"]

    # Build finale tasks and verify Act 4 closes 100% of loops.
    finale_tasks = build_branch_tasks(
        bible, target_act=4, num_acts=4, rng=random.Random(3)
    )
    assert len(finale_tasks) == 4
    assert all(t.phase_name == "FINALE_RESOLUTION" for t in finale_tasks)

    act4 = _make_option(
        "opt_4",
        "Cozy Sci-Fi",
        "Sunrise Returns the Harbor to Normal",
        resolved_loop_ids=["loop_1", "loop_2"],
    )
    bible = apply_selected_branch(bible, act4, act_number=4, num_acts=4)
    assert bible.unresolved_loops == []
    assert len(bible.chapters) == 4


def test_parse_turn_request_handles_json_and_natural_language() -> None:
    req_json = parse_turn_request('{"action": "start", "num_acts": 3}')
    assert req_json.action == "start"
    assert req_json.num_acts == 3

    req_choose = parse_turn_request("choose 2")
    assert req_choose.action == "choose"
    assert req_choose.option_id == "opt_2"

    req_status = parse_turn_request("show status")
    assert req_status.action == "status"


def test_parse_research_topics_handles_json_and_numbered_lists() -> None:
    json_raw = """```json
    [
      {
        "topic_id": "t1",
        "headline": "Big Movie Surprise",
        "category": "Entertainment",
        "fictional_inspiration_seed": "A projectionist discovers an alternate ending reel."
      }
    ]
    ```"""
    parsed_json = parse_research_topics(json_raw)
    assert len(parsed_json) == 1
    assert parsed_json[0]["headline"] == "Big Movie Surprise"

    numbered_raw = "1. [Sports] Championship overtime ends on a buzzer-beater."
    parsed_num = parse_research_topics(numbered_raw)
    assert len(parsed_num) == 1
    assert parsed_num[0]["category"] == "Sports"
    assert parsed_num[0]["headline"] == "Championship overtime ends on a buzzer-beater."
    assert parsed_num[0]["fictional_inspiration_seed"] == ""


def test_output_schemas_compatible_with_gemini_api_key_mode() -> None:
    """Ensure all LLM output schemas work in zero-GCP GEMINI_API_KEY mode."""
    client = genai.Client(api_key="test-key")
    for schema_cls in (StoryBranchOption,):
        t_schema(client._api_client, schema_cls)
