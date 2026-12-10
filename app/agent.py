"""Divergence ChronoEngine — ADK 2.x multi-agent Graph Workflow & App wiring.

Orchestrates:
  - Isolated `NewsResearchAgent` using ADK's built-in `google_search`
  - Deterministic Python curation (`validate_and_curate_topics` / `fetch_curated_fallback_trends`)
  - 4-way parallel Flash `SeedWriter`, `BranchWriter`, and `FinaleWriter` workers
  - Runner-wide `SafetyAndGuardrailsPlugin` and `DivergenceObservabilityPlugin`
  - Native `EventsCompactionConfig` + `ResumabilityConfig` + async memory consolidation
"""

from __future__ import annotations

import json
import logging
from typing import Any

from google.adk.agents import Agent
from google.adk.agents.context import Context
from google.adk.apps import App, ResumabilityConfig
from google.adk.events.event import Event
from google.adk.models import Gemini
from google.adk.tools import google_search
from google.adk.workflow import START, RetryConfig, Workflow, node
from google.genai import types

from app.config import EngineSettings, configure_auth_mode, get_settings
from app.logging_config import configure_logging
from app.plugins import DivergenceObservabilityPlugin, SafetyAndGuardrailsPlugin
from app.schemas import (
    GameTurnPayload,
    HeadlineCard,
    NewsTopic,
    StoryBible,
    StoryBranchOption,
)
from app.story_logic import (
    apply_selected_branch,
    build_branch_tasks,
    build_branch_writer_prompt,
    build_finale_writer_prompt,
    build_seed_writer_prompt,
    headline_cards_from_options,
    parse_research_topics,
    parse_turn_request,
    phase_spec_for_act,
    sample_seed_tasks,
)
from app.tools import (
    fetch_curated_fallback_trends,
    validate_and_curate_topics,
)

configure_auth_mode()
configure_logging()
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Static constitutions (cached prefix via Agent.static_instruction)
# ---------------------------------------------------------------------------

RESEARCH_CONSTITUTION = """
You are NewsResearchAgent for Divergence ChronoEngine.
Your sole responsibility is to gather 4 concise summaries of top, widely
recognizable general-audience news stories happening right now using google_search.

Rules:
- Search using lively general-audience queries like "trending news today pop
  culture entertainment sports viral" and "top headlines today everyone is
  talking about".
- Prioritize water-cooler stories a general audience would immediately recognize:
  pop culture, movies/music, celebrity buzz, big sports drama, viral internet
  moments, relatable everyday/consumer news (airlines, food, gaming, apps,
  shopping), and only the biggest, most talked-about tech or world headlines.
- Skip dry policy, academic research, or obscure niche industry stories.
- Keep the actual names of public figures, celebrities, companies, brands,
  products, sports teams, events, and specific real-world details (cities,
  titles, figures) in the news summaries so players immediately recognize the
  real-world story—never replace them with vague placeholders.
- Do NOT include private contact details or defamatory gossip about private
  individuals.
- Return ONLY a numbered list of 4 concise 1-sentence real-world news summaries
  in this exact format (no intro, no outro, no fictional twists):
  1. [Category] Concise 1-sentence summary of the real news story.
""".strip()

STORY_WRITER_CONSTITUTION = """
You are a master short-fiction author for Divergence ChronoEngine.
Rules enforced on EVERY chapter:
- Write at a clear, easy 5th-grade reading level: use short sentences, simple
  everyday words, and active verbs. Avoid dense vocabulary, flowery metaphors,
  or complicated phrasing.
- Use the real public figures, celebrities, companies, teams, and events from the
  real-world news story so players immediately recognize who and what the story
  is about—then spin a fun, clearly fictional alternate-timeline twist around them.
- Keep it playful and respectful: never include private contact details or
  mean-spirited defamation.
- Write fun, fast-paced, easy-to-follow prose that hits the requested word budget.
- Embrace the assigned genre wholeheartedly while preserving protagonist,
  setting, and continuity from previous acts.
- Track narrative threads rigorously in `new_loops`, `resolved_loop_ids`,
  `resolution_notes`, and `chekhovs_guns`.
- Return strictly valid JSON matching the StoryBranchOption output schema.
""".strip()

FINALE_WRITER_CONSTITUTION = """
You are the Finale Architect for Divergence ChronoEngine.
Your job is to craft an unforgettable, deeply satisfying closing chapter that
leaves the reader grinning and eager to play again.

Non-negotiable rules:
- Write at a clear, easy 5th-grade reading level: use short sentences, simple
  everyday words, and active verbs. Avoid dense vocabulary or flowery prose.
- Resolve 100% of every listed open loop explicitly in the prose—no hand-waving,
  no loose ends, and ZERO cliffhangers or sequel teases.
- Pay off at least one planted `chekhovs_gun` detail naturally.
- Blend the final genre lens gracefully with the story's established genre trail.
- Echo the original real-world news spark with a witty, easy-to-understand
  callback in `reality_callback_epilogue`.
- Set `new_loops` to [] and include every open loop ID in `resolved_loop_ids`.
""".strip()


# ---------------------------------------------------------------------------
# Helpers for model construction and background memory tasks
# ---------------------------------------------------------------------------


def _build_gemini(model_name: str) -> Gemini:
    return Gemini(
        model=model_name,
        retry_options=types.HttpRetryOptions(attempts=3),
    )


def _model_config(
    *,
    timeout_ms: int,
    thinking_level: str | None = None,
) -> types.GenerateContentConfig:
    kwargs: dict[str, Any] = {
        "http_options": types.HttpOptions(timeout=timeout_ms),
    }
    if thinking_level:
        kwargs["thinking_config"] = types.ThinkingConfig(thinking_level=thinking_level)
    return types.GenerateContentConfig(**kwargs)


def _extract_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if hasattr(value, "parts") and value.parts:
        return "\n".join(
            p.text for p in value.parts if getattr(p, "text", None)
        ).strip()
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return str(value or "")


# ---------------------------------------------------------------------------
# Sub-agent factories (one instance per parent per ADK rule)
# ---------------------------------------------------------------------------


def create_news_research_agent(settings: EngineSettings) -> Agent:
    """Dedicated google_search agent isolated from custom function tools."""
    return Agent(
        name="news_research_agent",
        model=_build_gemini(settings.model),
        static_instruction=RESEARCH_CONSTITUTION,
        instruction=(
            "Search the web right now using queries like 'trending news today pop "
            "culture entertainment sports viral' and 'top headlines today' and return "
            "a numbered list of 4 concise 1-sentence real-world news summaries."
        ),
        tools=[google_search],
        generate_content_config=_model_config(
            timeout_ms=settings.llm_timeout_ms, thinking_level="low"
        ),
    )


def create_seed_writer_agent(settings: EngineSettings) -> Agent:
    """Fast-tier parallel worker generating Act I opening stories + headlines."""
    return Agent(
        name="seed_writer_agent",
        model=_build_gemini(settings.model),
        static_instruction=STORY_WRITER_CONSTITUTION,
        instruction=(
            "Write Act 1 according to the exact JSON specification in the prompt."
        ),
        output_schema=StoryBranchOption,
        generate_content_config=_model_config(
            timeout_ms=settings.llm_timeout_ms, thinking_level="low"
        ),
    )


def create_branch_writer_agent(settings: EngineSettings) -> Agent:
    """Fast-tier parallel worker generating middle-act genre extensions."""
    return Agent(
        name="branch_writer_agent",
        model=_build_gemini(settings.model),
        static_instruction=STORY_WRITER_CONSTITUTION,
        instruction=(
            "Write the next genre-bent story segment according to the prompt."
        ),
        output_schema=StoryBranchOption,
        generate_content_config=_model_config(
            timeout_ms=settings.llm_timeout_ms, thinking_level="low"
        ),
    )


def create_finale_writer_agent(settings: EngineSettings) -> Agent:
    """Writer crafting closed-loop endings in a single parallel pass."""
    return Agent(
        name="finale_writer_agent",
        model=_build_gemini(settings.model),
        static_instruction=FINALE_WRITER_CONSTITUTION,
        instruction=(
            "Write the final closing chapter so 100% of open loops "
            "close with zero cliffhangers."
        ),
        output_schema=StoryBranchOption,
        generate_content_config=_model_config(
            timeout_ms=settings.llm_timeout_ms, thinking_level="low"
        ),
    )


# ---------------------------------------------------------------------------
# Root Workflow factory
# ---------------------------------------------------------------------------


def create_workflow(
    settings: EngineSettings | None = None,
    *,
    news_research_agent: Any | None = None,
    seed_writer_agent: Any | None = None,
    branch_writer_agent: Any | None = None,
    finale_writer_agent: Any | None = None,
) -> Workflow:
    """Assemble the Divergence ChronoEngine ADK 2.x Graph Workflow."""
    cfg = settings or get_settings()

    research_node = news_research_agent or create_news_research_agent(cfg)
    seed_writer = seed_writer_agent or create_seed_writer_agent(cfg)
    branch_writer = branch_writer_agent or create_branch_writer_agent(cfg)
    finale_writer = finale_writer_agent or create_finale_writer_agent(cfg)

    parallel_retry = RetryConfig(max_attempts=2, initial_delay=1.0)
    parallel_seed_writer = node(
        seed_writer,
        name="parallel_seed_writer",
        parallel_worker=True,
        max_parallel_workers=cfg.max_parallel_workers,
        retry_config=parallel_retry,
    )
    parallel_branch_writer = node(
        branch_writer,
        name="parallel_branch_writer",
        parallel_worker=True,
        max_parallel_workers=cfg.max_parallel_workers,
        retry_config=parallel_retry,
    )
    parallel_finale_writer = node(
        finale_writer,
        name="parallel_finale_writer",
        parallel_worker=True,
        max_parallel_workers=cfg.max_parallel_workers,
        retry_config=parallel_retry,
    )

    # 1. Entry router
    def parse_and_route_turn(ctx: Context, node_input: Any):
        req = parse_turn_request(node_input, default_num_acts=cfg.default_num_acts)
        current_phase = ctx.state.get("phase", "idle")
        logger.info(
            "Routing game turn.",
            extra={
                "event_type": "workflow_turn_routed",
                "action": req.action,
                "current_phase": current_phase,
                "act_number": ctx.state.get("act_number", 0),
                "num_acts": req.num_acts,
            },
        )

        if req.action == "status":
            return Event(output=req.model_dump(), route="status")

        if req.action == "start":
            if req.optional_story_seed:
                search_prompt = (
                    f"Search the web right now for 4 distinct, current real-world "
                    f"news stories, angles, or ripple effects closely related to: "
                    f"'{req.optional_story_seed}'. Return 4 concise 1-sentence summaries."
                )
            else:
                search_prompt = (
                    "Search for 4 fun, recognizable general-audience news stories "
                    "trending today—mix pop culture, celebrity buzz, big sports drama, "
                    "viral moments, relatable everyday/consumer news (food, travel, "
                    "gaming, apps), and only the biggest headline-grabbing tech or "
                    "world news. Return 4 concise 1-sentence summaries."
                )
            reset_state: dict[str, Any] = {
                "phase": "starting",
                "act_number": 0,
                "num_acts": req.num_acts,
                "optional_story_seed": req.optional_story_seed,
                "story_bible": None,
                "pending_options": [],
                "curated_topics": [],
                "roads_not_taken": [],
                "epilogue": None,
            }
            return Event(output=search_prompt, route="start", state=reset_state)

        # req.action == "choose"
        pending_raw = ctx.state.get("pending_options") or []
        if not pending_raw or current_phase not in {
            "awaiting_seed_choice",
            "awaiting_branch_choice",
            "awaiting_finale_choice",
        }:
            return Event(
                output={
                    "error": "No active headline options to choose from. Start a new story first."
                },
                route="status",
            )

        pending = [StoryBranchOption.model_validate(item) for item in pending_raw]
        chosen = next(
            (opt for opt in pending if opt.option_id == req.option_id),
            None,
        )
        if chosen is None:
            return Event(
                output={
                    "error": f"Unknown option_id '{req.option_id}'. Pick one of {[o.option_id for o in pending]}."
                },
                route="status",
            )

        num_acts = int(ctx.state.get("num_acts", cfg.default_num_acts))
        next_act = int(ctx.state.get("act_number", 0)) + 1
        existing_bible = (
            StoryBible.model_validate(ctx.state["story_bible"])
            if ctx.state.get("story_bible")
            else None
        )
        updated_bible = apply_selected_branch(
            existing_bible,
            chosen,
            act_number=next_act,
            num_acts=num_acts,
            optional_story_seed=ctx.state.get("optional_story_seed"),
        )

        skipped_cards = list(ctx.state.get("roads_not_taken") or [])
        for opt in pending:
            if opt.option_id != chosen.option_id:
                skipped_cards.append(
                    HeadlineCard(
                        option_id=opt.option_id,
                        genre=opt.genre,
                        headline=opt.headline,
                        is_finale=(next_act == num_acts),
                    ).model_dump()
                )

        if next_act >= num_acts:
            epilogue = chosen.reality_callback_epilogue or (
                f"Real-world spark: {updated_bible.news_spark}. "
                f"Your timeline traveled {' -> '.join(updated_bible.genre_trail)}."
            )
            return Event(
                output={"epilogue": epilogue},
                route="complete",
                state={
                    "phase": "completed",
                    "act_number": next_act,
                    "story_bible": updated_bible.model_dump(),
                    "pending_options": [],
                    "roads_not_taken": skipped_cards,
                    "epilogue": epilogue,
                },
            )

        upcoming_act = next_act + 1
        tasks = build_branch_tasks(
            updated_bible,
            target_act=upcoming_act,
            num_acts=num_acts,
        )
        upcoming_spec = phase_spec_for_act(upcoming_act, num_acts)
        common_state = {
            "act_number": next_act,
            "story_bible": updated_bible.model_dump(),
            "roads_not_taken": skipped_cards,
        }

        if upcoming_spec.is_finale:
            finale_prompts = [build_finale_writer_prompt(task) for task in tasks]
            return Event(
                output=finale_prompts,
                route="generate_finales",
                state={
                    **common_state,
                    "phase": "generating_finales",
                    "temp:finale_tasks": [t.model_dump() for t in tasks],
                },
            )

        branch_prompts = [build_branch_writer_prompt(task) for task in tasks]
        return Event(
            output=branch_prompts,
            route="generate_branches",
            state={
                **common_state,
                "phase": "generating_branches",
                "temp:branch_tasks": [t.model_dump() for t in tasks],
            },
        )

    # 2. Start branch: Research -> Deterministic Curation -> 4x Parallel SeedWriter -> Emit
    async def sample_seed_prompts(ctx: Context, node_input: Any):
        raw_text = _extract_text(node_input)
        parsed_topics = parse_research_topics(raw_text)
        curated_res = validate_and_curate_topics(raw_topics=parsed_topics, min_count=4)
        if curated_res.get("status") == "success":
            curated_raw = list(curated_res.get("topics") or [])
        else:
            fallback = fetch_curated_fallback_trends(count=4)
            curated_raw = list(fallback.get("topics") or [])

        topics = [NewsTopic.model_validate(item) for item in curated_raw]
        num_acts = int(ctx.state.get("num_acts", cfg.default_num_acts))
        optional_story_seed = ctx.state.get("optional_story_seed")

        tasks = sample_seed_tasks(
            topics,
            num_acts=num_acts,
            optional_story_seed=optional_story_seed,
        )
        prompts = [build_seed_writer_prompt(task) for task in tasks]
        return Event(
            output=prompts,
            state={
                "curated_topics": curated_raw,
                "temp:seed_tasks": [t.model_dump() for t in tasks],
            },
        )

    def emit_seed_choices(ctx: Context, node_input: list[dict[str, Any]]):
        seed_tasks = list(ctx.state.get("temp:seed_tasks") or [])
        options: list[StoryBranchOption] = []
        for idx, raw_opt in enumerate(node_input):
            opt_dict = dict(raw_opt)
            if idx < len(seed_tasks):
                opt_dict["option_id"] = seed_tasks[idx]["option_id"]
                opt_dict["genre"] = seed_tasks[idx]["genre"]
                # Always show the actual real-world news summary rather than SeedWriter's paraphrase.
                opt_dict["news_spark"] = seed_tasks[idx]["topic"]["headline"]
            options.append(StoryBranchOption.model_validate(opt_dict))

        num_acts = int(ctx.state.get("num_acts", cfg.default_num_acts))
        payload = GameTurnPayload(
            phase="awaiting_seed_choice",
            act_number=0,
            num_acts=num_acts,
            message=(
                "Four divergent worlds have sparked from today's headlines. "
                "Click a headline to step into Act 1."
            ),
            headline_choices=headline_cards_from_options(
                options, is_finale=False, include_news_spark=True
            ),
            story_so_far=[],
        )
        yield Event(
            content=types.Content(
                role="model",
                parts=[types.Part.from_text(text=payload.model_dump_json())],
            ),
            state={
                "phase": "awaiting_seed_choice",
                "pending_options": [o.model_dump() for o in options],
            },
        )
        yield Event(output=payload.model_dump())

    # 3. Advance branch: 4x Parallel BranchWriter / FinaleWriter -> Emit
    def emit_next_choices(ctx: Context, node_input: list[dict[str, Any]]):
        act_number = int(ctx.state.get("act_number", 1))
        num_acts = int(ctx.state.get("num_acts", cfg.default_num_acts))
        is_finale_choices = (act_number + 1) >= num_acts
        task_list = list(
            ctx.state.get(
                "temp:finale_tasks" if is_finale_choices else "temp:branch_tasks"
            )
            or []
        )

        bible = StoryBible.model_validate(ctx.state["story_bible"])
        open_loop_ids = [
            loop.loop_id for loop in bible.open_loops if loop.status != "resolved"
        ]

        options: list[StoryBranchOption] = []
        for idx, raw_opt in enumerate(node_input):
            opt_dict = dict(raw_opt)
            if idx < len(task_list):
                opt_dict["option_id"] = task_list[idx]["option_id"]
                opt_dict["genre"] = task_list[idx]["genre"]
            elif not opt_dict.get("option_id"):
                opt_dict["option_id"] = f"opt_{idx + 1}"

            if is_finale_choices:
                opt_dict["new_loops"] = []
                opt_dict["resolved_loop_ids"] = list(
                    dict.fromkeys(
                        list(opt_dict.get("resolved_loop_ids") or []) + open_loop_ids
                    )
                )
                if not opt_dict.get("reality_callback_epilogue"):
                    genre = opt_dict.get("genre", "")
                    opt_dict["reality_callback_epilogue"] = (
                        f"Real-world spark: {bible.news_spark}. "
                        f"Your timeline bent it across {' -> '.join(bible.genre_trail + [genre])}."
                    )
            options.append(StoryBranchOption.model_validate(opt_dict))
        next_phase = (
            "awaiting_finale_choice" if is_finale_choices else "awaiting_branch_choice"
        )
        msg = (
            "Final choice! Pick the ending headline to reveal your closed-loop finale."
            if is_finale_choices
            else f"Act {act_number} unlocked. Choose the next genre twist for Act {act_number + 1}."
        )
        payload = GameTurnPayload(
            phase=next_phase,
            act_number=act_number,
            num_acts=num_acts,
            message=msg,
            headline_choices=headline_cards_from_options(
                options, is_finale=is_finale_choices
            ),
            story_so_far=bible.chapters,
            story_bible=bible,
            open_loops_total=len(bible.open_loops),
            open_loops_resolved=sum(
                1 for loop in bible.open_loops if loop.status == "resolved"
            ),
        )
        yield Event(
            content=types.Content(
                role="model",
                parts=[types.Part.from_text(text=payload.model_dump_json())],
            ),
            state={
                "phase": next_phase,
                "pending_options": [o.model_dump() for o in options],
            },
        )
        yield Event(output=payload.model_dump())

    # 4. Complete story: instant reveal + non-blocking async memory consolidation
    def reveal_completed_story(ctx: Context, node_input: dict[str, Any]):
        bible = StoryBible.model_validate(ctx.state["story_bible"])
        act_number = int(ctx.state.get("act_number", len(bible.chapters)))
        num_acts = int(ctx.state.get("num_acts", cfg.default_num_acts))
        epilogue = str(node_input.get("epilogue") or ctx.state.get("epilogue") or "")
        skipped = [
            HeadlineCard.model_validate(item)
            for item in (ctx.state.get("roads_not_taken") or [])
        ]

        payload = GameTurnPayload(
            phase="completed",
            act_number=act_number,
            num_acts=num_acts,
            message="Timeline concluded! Every open loop has been closed.",
            headline_choices=[],
            story_so_far=bible.chapters,
            story_bible=bible,
            epilogue=epilogue,
            roads_not_taken=skipped[-6:],
            open_loops_total=len(bible.open_loops),
            open_loops_resolved=sum(
                1 for loop in bible.open_loops if loop.status == "resolved"
            ),
        )
        yield Event(
            content=types.Content(
                role="model",
                parts=[types.Part.from_text(text=payload.model_dump_json())],
            )
        )
        yield Event(output=payload.model_dump())

    # 5. Status / error snapshot emitter
    def emit_status(ctx: Context, node_input: dict[str, Any]):
        bible = (
            StoryBible.model_validate(ctx.state["story_bible"])
            if ctx.state.get("story_bible")
            else None
        )
        phase = ctx.state.get("phase", "idle")
        if phase not in {
            "awaiting_seed_choice",
            "awaiting_branch_choice",
            "awaiting_finale_choice",
            "completed",
            "blocked",
            "idle",
        }:
            phase = "idle"
        pending = [
            StoryBranchOption.model_validate(item)
            for item in (ctx.state.get("pending_options") or [])
        ]
        msg = (
            str(node_input["error"])
            if isinstance(node_input, dict) and node_input.get("error")
            else f"Current game phase: {phase}."
        )
        payload = GameTurnPayload(
            phase=phase,
            act_number=int(ctx.state.get("act_number", 0)),
            num_acts=int(ctx.state.get("num_acts", cfg.default_num_acts)),
            message=msg,
            headline_choices=headline_cards_from_options(
                pending,
                is_finale=(phase == "awaiting_finale_choice"),
                include_news_spark=(phase == "awaiting_seed_choice"),
            ),
            story_so_far=bible.chapters if bible else [],
            story_bible=bible,
            epilogue=ctx.state.get("epilogue"),
            open_loops_total=len(bible.open_loops) if bible else 0,
            open_loops_resolved=(
                sum(1 for loop in bible.open_loops if loop.status == "resolved")
                if bible
                else 0
            ),
        )
        yield Event(
            content=types.Content(
                role="model",
                parts=[types.Part.from_text(text=payload.model_dump_json())],
            )
        )
        yield Event(output=payload.model_dump())

    return Workflow(
        name="divergence_chronoengine",
        description=(
            "Alternate-timeline, news-inspired choose-your-own-adventure multi-agent "
            "workflow with parallel genre generation and closed-loop finale critique."
        ),
        edges=[
            (START, parse_and_route_turn),
            (
                parse_and_route_turn,
                {
                    "start": research_node,
                    "generate_branches": parallel_branch_writer,
                    "generate_finales": parallel_finale_writer,
                    "complete": reveal_completed_story,
                    "status": emit_status,
                },
            ),
            # Start path
            (research_node, sample_seed_prompts),
            (sample_seed_prompts, parallel_seed_writer),
            (parallel_seed_writer, emit_seed_choices),
            # Branch & Finale paths
            (parallel_branch_writer, emit_next_choices),
            (parallel_finale_writer, emit_next_choices),
        ],
    )


def create_app(
    settings: EngineSettings | None = None,
    workflow: Workflow | None = None,
) -> App:
    """Build the ADK App with plugins and resumability."""
    cfg = settings or get_settings()
    root = workflow or create_workflow(cfg)
    return App(
        name="app",
        root_agent=root,
        plugins=[
            SafetyAndGuardrailsPlugin(),
            DivergenceObservabilityPlugin(),
        ],
        resumability_config=ResumabilityConfig(is_resumable=True),
    )


# Standard ADK & agents-cli exports (keep `root_agent` and `app` names).
_DEFAULT_SETTINGS = get_settings()
root_agent = create_workflow(_DEFAULT_SETTINGS)
app = create_app(_DEFAULT_SETTINGS, workflow=root_agent)
