"""Deterministic narrative pacing, genre sampling, StoryBible updates, and prompt builders.

Keeping deterministic game rules in plain Python ensures predictable act pacing,
strict open-loop invariants, and full unit-test coverage independent of LLMs.
"""

from __future__ import annotations

import json
import random
import re
from dataclasses import dataclass
from typing import Any

from app.config import get_settings
from app.schemas import (
    BranchGenerationTask,
    ChapterSummary,
    HeadlineCard,
    NewsTopic,
    OpenLoop,
    SeedGenerationTask,
    StoryBible,
    StoryBranchOption,
    TurnRequest,
)


@dataclass(frozen=True)
class ActPhaseSpec:
    """Rules governing a specific act number within a `num_acts`-act story."""

    act_number: int
    phase_name: str
    allow_new_loops: bool
    max_new_loops: int
    word_budget: int
    is_finale: bool


def phase_spec_for_act(act_number: int, num_acts: int) -> ActPhaseSpec:
    """Map `(act_number, num_acts)` onto deterministic narrative arc rules."""
    if num_acts < 3 or num_acts > 5:
        raise ValueError(f"num_acts must be between 3 and 5, got {num_acts}")
    if act_number < 1 or act_number > num_acts:
        raise ValueError(
            f"act_number must be between 1 and {num_acts}, got {act_number}"
        )

    if act_number == 1:
        return ActPhaseSpec(
            act_number=1,
            phase_name="INCITING_DIVERGENCE",
            allow_new_loops=True,
            max_new_loops=3,
            word_budget=155,
            is_finale=False,
        )
    if act_number == num_acts:
        return ActPhaseSpec(
            act_number=act_number,
            phase_name="FINALE_RESOLUTION",
            allow_new_loops=False,
            max_new_loops=0,
            word_budget=225,
            is_finale=True,
        )
    if num_acts >= 4 and act_number == num_acts - 1:
        # Penultimate act raises stakes without opening new unresolved mysteries.
        return ActPhaseSpec(
            act_number=act_number,
            phase_name="CRISIS_CONVERGENCE",
            allow_new_loops=False,
            max_new_loops=0,
            word_budget=175,
            is_finale=False,
        )
    return ActPhaseSpec(
        act_number=act_number,
        phase_name="ESCALATION_PIVOT",
        allow_new_loops=True,
        max_new_loops=1,
        word_budget=175,
        is_finale=False,
    )


def sample_genres(
    count: int = 4,
    *,
    exclude_immediate: str | None = None,
    rng: random.Random | None = None,
) -> list[str]:
    """Randomly choose `count` distinct genres, avoiding immediate back-to-back repeats."""
    generator = rng or random.Random()
    configured_genres = get_settings().genres
    pool = [g for g in configured_genres if g != exclude_immediate]
    if len(pool) < count:
        pool = list(configured_genres)
    return generator.sample(pool, k=min(count, len(pool)))


def sample_seed_tasks(
    topics: list[NewsTopic],
    *,
    num_acts: int = 4,
    optional_story_seed: str | None = None,
    past_genre_trails: list[str] | None = None,
    rng: random.Random | None = None,
) -> list[SeedGenerationTask]:
    """Pair the 4 curated topics with 4 distinct randomly chosen genres."""
    generator = rng or random.Random()
    chosen_topics = list(topics[:4])
    chosen_genres = sample_genres(count=len(chosen_topics), rng=generator)

    return [
        SeedGenerationTask(
            option_id=f"opt_{idx + 1}",
            genre=genre,
            topic=topic,
            num_acts=num_acts,
            optional_story_seed=optional_story_seed,
            past_genre_trails=list(past_genre_trails or []),
        )
        for idx, (topic, genre) in enumerate(
            zip(chosen_topics, chosen_genres, strict=True)
        )
    ]


def build_branch_tasks(
    story_bible: StoryBible,
    *,
    target_act: int,
    num_acts: int,
    rng: random.Random | None = None,
) -> list[BranchGenerationTask]:
    """Create 4 parallel genre-extension tasks for the upcoming beat."""
    spec = phase_spec_for_act(target_act, num_acts)
    last_genre = story_bible.genre_trail[-1] if story_bible.genre_trail else None
    chosen_genres = sample_genres(count=4, exclude_immediate=last_genre, rng=rng)

    return [
        BranchGenerationTask(
            option_id=f"opt_{idx + 1}",
            genre=genre,
            target_act=target_act,
            num_acts=num_acts,
            phase_name=spec.phase_name,
            allow_new_loops=spec.allow_new_loops,
            max_new_loops=spec.max_new_loops,
            word_budget=spec.word_budget,
            story_bible=story_bible,
        )
        for idx, genre in enumerate(chosen_genres)
    ]


def apply_selected_branch(
    existing_bible: StoryBible | None,
    chosen: StoryBranchOption,
    *,
    act_number: int,
    num_acts: int,
    optional_story_seed: str | None = None,
) -> StoryBible:
    """Apply the player's clicked branch to the StoryBible and enforce act invariants."""
    spec = phase_spec_for_act(act_number, num_acts)

    chapter = ChapterSummary(
        act_number=act_number,
        phase_name=spec.phase_name,
        genre=chosen.genre,
        headline=chosen.headline,
        chapter_text=chosen.chapter_text,
    )

    if existing_bible is None or act_number == 1:
        initial_loops: list[OpenLoop] = []
        for idx, loop in enumerate(chosen.new_loops[: spec.max_new_loops], start=1):
            initial_loops.append(
                OpenLoop(
                    loop_id=loop.loop_id or f"loop_{idx}",
                    description=loop.description,
                    introduced_act=1,
                    status="open",
                )
            )
        if not initial_loops:
            # Guarantee at least one concrete narrative thread to pay off by finale.
            initial_loops.append(
                OpenLoop(
                    loop_id="loop_1",
                    description=f"Uncover what is really behind: {chosen.headline}",
                    introduced_act=1,
                    status="open",
                )
            )
        return StoryBible(
            protagonist=chosen.protagonist.strip() or "An unwitting local insider",
            setting=chosen.setting.strip() or "A slightly off-kilter modern city",
            news_spark=chosen.news_spark.strip() or chosen.headline,
            optional_story_seed=optional_story_seed,
            tone_blend=chosen.genre,
            chekhovs_guns=[g.strip() for g in chosen.chekhovs_guns if g.strip()][:4],
            open_loops=initial_loops,
            genre_trail=[chosen.genre],
            chapters=[chapter],
        )

    updated = existing_bible.model_copy(deep=True)
    updated.chapters.append(chapter)
    updated.genre_trail.append(chosen.genre)
    updated.tone_blend = " -> ".join(updated.genre_trail)

    # Planted clues / props (deduplicated)
    existing_guns = {g.lower() for g in updated.chekhovs_guns}
    for gun in chosen.chekhovs_guns:
        cleaned = gun.strip()
        if cleaned and cleaned.lower() not in existing_guns:
            updated.chekhovs_guns.append(cleaned)
            existing_guns.add(cleaned.lower())

    # Mark explicitly resolved loops
    resolved_set = set(chosen.resolved_loop_ids)
    notes_by_id = {item.loop_id: item.note for item in chosen.resolution_notes}
    for loop in updated.open_loops:
        if loop.loop_id in resolved_set or spec.is_finale:
            loop.status = "resolved"
            note = notes_by_id.get(loop.loop_id)
            if note:
                loop.resolution_note = note
            elif not loop.resolution_note:
                loop.resolution_note = (
                    f"Resolved in Act {act_number}: {chosen.headline}"
                )

    # Enforce act invariant: Act N-1 (when N>=4) and Act N cannot add new open loops.
    if spec.allow_new_loops and spec.max_new_loops > 0:
        existing_ids = {loop.loop_id for loop in updated.open_loops}
        added = 0
        for loop in chosen.new_loops:
            if added >= spec.max_new_loops:
                break
            next_id = (
                loop.loop_id
                if loop.loop_id not in existing_ids
                else f"loop_{len(updated.open_loops) + 1}"
            )
            updated.open_loops.append(
                OpenLoop(
                    loop_id=next_id,
                    description=loop.description,
                    introduced_act=act_number,
                    status="open",
                )
            )
            existing_ids.add(next_id)
            added += 1

    return updated


def parse_turn_request(raw_input: Any, *, default_num_acts: int = 4) -> TurnRequest:
    """Parse either structured JSON or simple natural-language turn instructions."""
    if isinstance(raw_input, TurnRequest):
        return raw_input

    text = ""
    if isinstance(raw_input, dict):
        return TurnRequest.model_validate(raw_input)
    if isinstance(raw_input, str):
        text = raw_input.strip()
    elif hasattr(raw_input, "parts") and raw_input.parts:
        text = " ".join(
            p.text for p in raw_input.parts if getattr(p, "text", None)
        ).strip()

    if text.startswith("{"):
        try:
            data = json.loads(text)
            if isinstance(data, dict):
                return TurnRequest.model_validate(data)
        except Exception:
            pass

    lower = text.lower()
    if "status" in lower or "story bible" in lower:
        return TurnRequest(action="status")

    choose_match = re.search(r"(?:opt_|option\s*|choose\s*|pick\s*|#)(\d)", lower)
    if choose_match or lower in {"1", "2", "3", "4"}:
        num = choose_match.group(1) if choose_match else lower
        return TurnRequest(action="choose", option_id=f"opt_{num}")

    acts_match = re.search(r"\b([345])\s*[- ]?(?:act|beat)", lower)
    num_acts = int(acts_match.group(1)) if acts_match else default_num_acts
    theme = None
    if text and not re.fullmatch(
        r"(?:start|new game|begin|play|hi|hello)[!.\s]*", lower
    ):
        if "start" not in lower[:12]:
            theme = text[:160]
    return TurnRequest(action="start", num_acts=num_acts, optional_story_seed=theme)


def parse_research_topics(raw_text: str) -> list[dict[str, Any]]:
    """Parse JSON or numbered-list topics from NewsResearchAgent output."""
    text = (raw_text or "").strip()
    if not text:
        return []

    # Strip optional markdown code fences around JSON output.
    fenced = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE).strip()
    candidate = fenced
    if not candidate.startswith("["):
        start = fenced.find("[")
        end = fenced.rfind("]")
        if start != -1 and end > start:
            candidate = fenced[start : end + 1]

    if candidate.startswith("["):
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, list):
                return [item for item in parsed if isinstance(item, dict)]
        except json.JSONDecodeError:
            pass

    # Fallback: parse numbered lines like "1. [Category] Concise news summary".
    topics: list[dict[str, Any]] = []
    for idx, line in enumerate(text.splitlines(), start=1):
        cleaned = re.sub(r"^\s*(?:\d+[.)]|[-*])\s*", "", line).strip()
        if len(cleaned) < 5:
            continue
        cat_match = re.match(r"^\[([^\]]+)\]\s*(.+)$", cleaned)
        category = cat_match.group(1).strip() if cat_match else "General"
        headline = cat_match.group(2).strip() if cat_match else cleaned
        topics.append(
            {
                "topic_id": f"topic_{idx}",
                "headline": headline,
                "category": category,
                "fictional_inspiration_seed": "",
            }
        )
    return topics


def headline_cards_from_options(
    options: list[StoryBranchOption],
    *,
    is_finale: bool = False,
    include_news_spark: bool = False,
) -> list[HeadlineCard]:
    """Extract only public clickable headline cards (hiding prose until selected)."""
    return [
        HeadlineCard(
            option_id=opt.option_id,
            genre=opt.genre,
            headline=opt.headline,
            is_finale=is_finale,
            news_spark=(opt.news_spark.strip() or None) if include_news_spark else None,
        )
        for opt in options
    ]


def build_seed_writer_prompt(task: SeedGenerationTask) -> str:
    """Format the per-worker prompt for SeedWriter (Act I)."""
    theme_line = (
        f"- REQUIRED player theme cue (make this central to the conflict, stakes, and headline): {task.optional_story_seed}\n"
        if task.optional_story_seed
        else ""
    )
    memory_line = (
        f"- Past player genre trails (avoid repeating exact clichés): {', '.join(task.past_genre_trails[-3:])}\n"
        if task.past_genre_trails
        else ""
    )
    seed_line = (
        f"- Fictional inspiration premise: {task.topic.fictional_inspiration_seed}\n"
        if task.topic.fictional_inspiration_seed
        else ""
    )
    return (
        f"Write Act 1 of a {task.num_acts}-act fictional short story.\n"
        f"- option_id: {task.option_id}\n"
        f"- Assigned genre: {task.genre}\n"
        f"- Real-world news story (use the real public figures, companies, and events as your characters in a fun alternate-timeline twist): "
        f"{task.topic.headline} ({task.topic.category})\n"
        f"{seed_line}"
        f"{theme_line}"
        f"{memory_line}"
        "- Target length: ~145–165 words of vivid, easy-to-read prose.\n"
        "- Center the story on the recognizable real-world figure/group from the news, "
        "1 memorable setting, 1–2 concrete planted details (chekhovs_guns), and 2 concrete "
        "open_loops (loop_1, loop_2) with introduced_act=1 and status='open'.\n"
        "- Make `headline` punchy, intriguing, and genre-flavored (8–14 words).\n"
        "- Return ONLY valid JSON matching the StoryBranchOption schema."
    )


def build_branch_writer_prompt(task: BranchGenerationTask) -> str:
    """Format the per-worker prompt for BranchWriter (Acts 2 .. N-1)."""
    bible = task.story_bible
    story_so_far = "\n\n".join(
        f"[Act {c.act_number} | {c.genre}] {c.headline}\n{c.chapter_text}"
        for c in bible.chapters
    )
    open_loops_text = "\n".join(
        f"- {loop.loop_id} ({loop.status}): {loop.description}"
        for loop in bible.open_loops
    )
    loop_rule = (
        f"You MAY open at most {task.max_new_loops} new open loop (introduced_act={task.target_act})."
        if task.allow_new_loops
        else "STRICT RULE: This is the convergence act before the finale. Open ZERO new loops (new_loops=[]). Escalate the existing open loops toward climax!"
    )
    theme_anchor = (
        f"- Player theme anchor (keep the conflict tied to this): {bible.optional_story_seed}\n"
        if bible.optional_story_seed
        else ""
    )
    return (
        f"Write Act {task.target_act} of {task.num_acts} ({task.phase_name}).\n"
        f"- option_id: {task.option_id}\n"
        f"- New genre lens to blend into the ongoing world: {task.genre}\n"
        f"- Genre trail so far: {' -> '.join(bible.genre_trail)}\n"
        f"{theme_anchor}"
        f"- Protagonist: {bible.protagonist}\n"
        f"- Setting: {bible.setting}\n"
        f"- Planted Chekhov's guns: {', '.join(bible.chekhovs_guns) or 'None yet'}\n"
        f"- Existing open loops:\n{open_loops_text}\n"
        f"- {loop_rule}\n"
        f"- Target length: ~{task.word_budget - 15}–{task.word_budget + 15} words.\n\n"
        f"STORY SO FAR:\n{story_so_far}\n\n"
        "Continue directly with the same protagonist and continuity, shifting tone cleanly "
        "into the new genre without jarring tonal amnesia. Return ONLY valid JSON matching "
        "the StoryBranchOption schema."
    )


def build_finale_writer_prompt(task: BranchGenerationTask) -> str:
    """Format the FinaleWriter prompt."""
    bible = task.story_bible
    story_so_far = "\n\n".join(
        f"[Act {c.act_number} | {c.genre}] {c.headline}\n{c.chapter_text}"
        for c in bible.chapters
    )
    open_loops = [loop for loop in bible.open_loops if loop.status != "resolved"]
    required_loops_text = (
        "\n".join(f"- {loop.loop_id}: {loop.description}" for loop in open_loops)
        or "- (Close all story threads cleanly)"
    )

    theme_anchor = (
        f"- Player theme anchor (keep the resolution tied to this): {bible.optional_story_seed}\n"
        if bible.optional_story_seed
        else ""
    )
    return (
        f"Write the FINAL Act (Act {task.target_act} of {task.num_acts} — FINALE_RESOLUTION).\n"
        f"- option_id: {task.option_id}\n"
        f"- Finale genre lens: {task.genre}\n"
        f"- Full Genre Trail: {' -> '.join(bible.genre_trail)} -> {task.genre}\n"
        f"- Original real-world news spark to echo cleverly: {bible.news_spark}\n"
        f"{theme_anchor}"
        f"- Protagonist: {bible.protagonist}\n"
        f"- Planted Chekhov's guns (pay off at least one!): {', '.join(bible.chekhovs_guns) or 'N/A'}\n"
        f"- REQUIRED OPEN LOOPS TO EXPLICITLY RESOLVE IN PROSE (100% MUST CLOSE):\n{required_loops_text}\n"
        f"- Target length: ~200–250 words.\n"
        "- STRICT RULES:\n"
        "  1. NO cliffhangers, NO 'to be continued', NO sudden sequel tease.\n"
        "  2. Set `new_loops` to [] and list EVERY resolved loop ID in `resolved_loop_ids` "
        'with a short explanation entry (`{"loop_id": ..., "note": ...}`) in `resolution_notes`.\n'
        "  3. Populate `reality_callback_epilogue` with a punchy 2-sentence 'Reality Spark vs. Your Timeline' note.\n\n"
        f"STORY SO FAR:\n{story_so_far}\n\n"
        "Return ONLY valid JSON matching the StoryBranchOption schema."
    )
