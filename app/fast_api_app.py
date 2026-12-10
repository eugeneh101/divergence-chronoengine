# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""FastAPI entrypoint serving ADK routes, A2A routes, and the Divergence ChronoEngine UI."""

from __future__ import annotations

import contextlib
import json
import logging
import math
import os
import threading
import time
import uuid
from collections import deque
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any, Literal

from a2a.server.tasks import InMemoryTaskStore
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from google.adk.cli.fast_api import get_fast_api_app
from google.adk.runners import Runner
from google.genai import types
from pydantic import BaseModel, Field

from app.app_utils import services
from app.app_utils.a2a import attach_a2a_routes
from app.config import get_settings
from app.logging_config import configure_logging
from app.schemas import GameTurnPayload, HeadlineCard, StoryBible, StoryBranchOption

load_dotenv()
configure_logging()
logger = logging.getLogger(__name__)

allow_origins = (
    os.getenv("ALLOW_ORIGINS", "").split(",") if os.getenv("ALLOW_ORIGINS") else None
)
otel_to_cloud = False
os.environ.setdefault("OTEL_TRACES_SAMPLER", "always_on")

AGENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC_DIR = Path(__file__).resolve().parent / "static"


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    from app.agent import app as adk_app
    from app.agent import root_agent

    runner = Runner(
        app=adk_app,
        session_service=services.get_session_service(),
        memory_service=services.get_memory_service(),
        artifact_service=services.get_artifact_service(),
        auto_create_session=True,
    )
    app.state.runner = runner
    app.state.agent_app_name = adk_app.name
    await attach_a2a_routes(
        app,
        agent=root_agent,
        runner=runner,
        task_store=InMemoryTaskStore(),
        rpc_path=f"/a2a/{adk_app.name}",
    )
    yield


app: FastAPI = get_fast_api_app(
    agents_dir=AGENT_DIR,
    web=True,
    artifact_service_uri=services.ARTIFACT_SERVICE_URI,
    memory_service_uri=services.MEMORY_SERVICE_URI,
    allow_origins=allow_origins,
    session_service_uri=services.SESSION_SERVICE_URI,
    otel_to_cloud=otel_to_cloud,
    lifespan=lifespan,
)
app.title = "Divergence ChronoEngine"
app.description = "Alternate-timeline, news-inspired choose-your-own-adventure ADK 2.x multi-agent app."


# ---------------------------------------------------------------------------
# Bare-bones Phase 1 Game UI & API routes (driving the shared ADK Runner)
# ---------------------------------------------------------------------------


class GameTurnApiRequest(BaseModel):
    """JSON body for POST /api/game/turn."""

    session_id: str | None = None
    user_id: str = Field(default="local_player")
    action: Literal["start", "choose", "status"]
    num_acts: int | None = Field(default=None, ge=3, le=5)
    option_id: str | None = None
    optional_story_seed: str | None = Field(default=None, max_length=200)


def _parse_payload_from_events(events: list[Any]) -> dict[str, Any] | None:
    """Extract the final GameTurnPayload from workflow events."""
    payload: dict[str, Any] | None = None
    for event in events:
        if event.content and event.content.parts:
            for part in event.content.parts:
                if not part.text:
                    continue
                text = part.text.strip()
                if text.startswith("{"):
                    try:
                        parsed = json.loads(text)
                        if isinstance(parsed, dict) and "phase" in parsed:
                            payload = parsed
                    except json.JSONDecodeError:
                        pass
    return payload


async def _ensure_session(
    runner: Runner, app_name: str, user_id: str, session_id: str | None
) -> str:
    if session_id:
        existing = await runner.session_service.get_session(
            app_name=app_name, user_id=user_id, session_id=session_id
        )
        if existing is not None:
            return existing.id
    created = await runner.session_service.create_session(
        app_name=app_name,
        user_id=user_id,
        session_id=session_id or f"game_{uuid.uuid4().hex[:10]}",
    )
    return created.id


# Replace default `/` redirect so root opens our bare-bones game UI directly
# while keeping ADK developer UI accessible at `/dev-ui`.
app.router.routes = [r for r in app.router.routes if getattr(r, "path", None) != "/"]


@app.get("/", include_in_schema=False)
@app.get("/play", include_in_schema=False)
async def serve_game_ui() -> FileResponse:
    """Serve the Phase 1 bare-bones HTML/JS game interface."""
    return FileResponse(STATIC_DIR / "index.html")


class SlidingWindowRateLimiter:
    """Thread-safe sliding-window rate limiter for new game starts."""

    def __init__(
        self,
        *,
        window_seconds: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._window_seconds = window_seconds
        self._clock = clock
        self._timestamps: deque[float] = deque()
        self._lock = threading.Lock()

    def allow(self, *, max_requests: int) -> tuple[bool, int]:
        """Record a request if under `max_requests` per window; else return retry seconds."""
        if max_requests <= 0:
            return True, 0

        now = self._clock()
        cutoff = now - self._window_seconds
        with self._lock:
            while self._timestamps and self._timestamps[0] <= cutoff:
                self._timestamps.popleft()
            if len(self._timestamps) >= max_requests:
                retry_after = max(
                    1, math.ceil(self._timestamps[0] + self._window_seconds - now)
                )
                return False, retry_after
            self._timestamps.append(now)
            return True, 0

    def reset(self) -> None:
        """Clear recorded request timestamps."""
        with self._lock:
            self._timestamps.clear()


_game_start_limiter = SlidingWindowRateLimiter(window_seconds=60.0)
_choose_turn_limiter = SlidingWindowRateLimiter(window_seconds=60.0)


def _enforce_rate_limit(
    *,
    limiter: SlidingWindowRateLimiter,
    max_requests: int,
    action_label: str,
) -> None:
    """Raise HTTP 429 when `action_label` exceeds `max_requests` per minute."""
    allowed, retry_after = limiter.allow(max_requests=max_requests)
    if not allowed:
        logger.warning(
            "Rate limit exceeded for game turn action.",
            extra={
                "event_type": "rate_limit_exceeded",
                "action": action_label,
                "max_per_minute": max_requests,
                "retry_after_seconds": retry_after,
            },
        )
        raise HTTPException(
            status_code=429,
            detail=(
                f"Rate limit exceeded: at most {max_requests} '{action_label}' "
                f"requests allowed per minute. Try again in {retry_after}s."
            ),
            headers={"Retry-After": str(retry_after)},
        )


_PARALLEL_NODE_LABELS: dict[str, str] = {
    "parallel_seed_writer": "SeedWriter",
    "parallel_branch_writer": "BranchWriter",
    "parallel_finale_writer": "FinaleWriter",
}


def _sse_event(data: dict[str, Any]) -> str:
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


def _prepare_turn_request(req: GameTurnApiRequest) -> str:
    """Enforce rate limits and serialize the normalized turn payload."""
    settings = get_settings()
    if req.action == "start":
        _enforce_rate_limit(
            limiter=_game_start_limiter,
            max_requests=settings.max_games_per_minute,
            action_label="start",
        )
    elif req.action == "choose":
        _enforce_rate_limit(
            limiter=_choose_turn_limiter,
            max_requests=settings.max_choose_turns_per_minute,
            action_label="choose",
        )

    request_data = req.model_dump(exclude={"session_id", "user_id"}, exclude_none=True)
    if req.action == "start" and "num_acts" not in request_data:
        request_data["num_acts"] = settings.default_num_acts
    return json.dumps(request_data)


@app.post("/api/game/turn")
async def run_game_turn(req: GameTurnApiRequest) -> dict[str, Any]:
    """Execute one game turn through the shared ADK Runner."""
    turn_json = _prepare_turn_request(req)
    runner: Runner = app.state.runner
    app_name: str = app.state.agent_app_name
    session_id = await _ensure_session(runner, app_name, req.user_id, req.session_id)

    events: list[Any] = []
    async for event in runner.run_async(
        user_id=req.user_id,
        session_id=session_id,
        new_message=types.Content(
            role="user", parts=[types.Part.from_text(text=turn_json)]
        ),
    ):
        events.append(event)

    payload = _parse_payload_from_events(events)
    return {
        "session_id": session_id,
        "user_id": req.user_id,
        "payload": payload,
    }


@app.post("/api/game/turn/stream")
async def stream_game_turn(req: GameTurnApiRequest) -> StreamingResponse:
    """Execute one game turn and stream live agent progress events via SSE."""
    turn_json = _prepare_turn_request(req)
    runner: Runner = app.state.runner
    app_name: str = app.state.agent_app_name
    session_id = await _ensure_session(runner, app_name, req.user_id, req.session_id)

    async def _event_stream() -> AsyncIterator[str]:
        started = time.monotonic()
        if req.action == "start":
            initial_stage = "NewsResearchAgent (searching live news)"
            initial_key = "news_research_agent"
        elif req.action == "choose":
            session = await runner.session_service.get_session(
                app_name=app_name, user_id=req.user_id, session_id=session_id
            )
            state = session.state if session else {}
            next_act = int(state.get("act_number", 0)) + 1
            num_acts = int(state.get("num_acts", get_settings().default_num_acts))
            if next_act >= num_acts:
                initial_stage = "reveal_completed_story (assembling finale)"
                initial_key = "reveal_completed_story"
            elif next_act + 1 >= num_acts:
                initial_stage = "FinaleWriter (0/4 ready)"
                initial_key = "parallel_finale_writer"
            else:
                initial_stage = "BranchWriter (0/4 ready)"
                initial_key = "parallel_branch_writer"
        else:
            initial_stage = "Processing turn"
            initial_key = "status"
        yield _sse_event(
            {
                "type": "progress",
                "agent": initial_stage,
                "agent_key": initial_key,
                "elapsed_s": 0.0,
            }
        )

        events: list[Any] = []
        research_done = False
        worker_counts: dict[str, int] = {}
        try:
            async for event in runner.run_async(
                user_id=req.user_id,
                session_id=session_id,
                new_message=types.Content(
                    role="user", parts=[types.Part.from_text(text=turn_json)]
                ),
            ):
                events.append(event)
                author = getattr(event, "author", None)
                if author == "news_research_agent" and not research_done:
                    research_done = True
                    yield _sse_event(
                        {
                            "type": "progress",
                            "agent": "SeedWriter (0/4 ready)",
                            "agent_key": "parallel_seed_writer",
                            "elapsed_s": round(time.monotonic() - started, 1),
                        }
                    )
                elif author in _PARALLEL_NODE_LABELS:
                    count = min(4, worker_counts.get(author, 0) + 1)
                    worker_counts[author] = count
                    label = _PARALLEL_NODE_LABELS[author]
                    yield _sse_event(
                        {
                            "type": "progress",
                            "agent": f"{label} ({count}/4 ready)",
                            "agent_key": author,
                            "elapsed_s": round(time.monotonic() - started, 1),
                        }
                    )
            payload = _parse_payload_from_events(events)
            yield _sse_event(
                {
                    "type": "result",
                    "session_id": session_id,
                    "user_id": req.user_id,
                    "payload": payload,
                    "elapsed_s": round(time.monotonic() - started, 1),
                }
            )
        except Exception as exc:
            logger.error(
                "Error during streamed game turn.",
                extra={"event_type": "stream_turn_error", "error": str(exc)},
            )
            yield _sse_event({"type": "error", "message": str(exc)})

    return StreamingResponse(_event_stream(), media_type="text/event-stream")


@app.get("/api/game/preview/{session_id}/{option_id}")
async def preview_clicked_option(
    session_id: str, option_id: str, user_id: str = "local_player"
) -> dict[str, Any]:
    """Return the already-generated prose for a clicked headline immediately.

    Allows the UI to display the clicked chapter with near-zero latency while
    the next 4 parallel genre extensions are being generated in the background.
    """
    runner: Runner = app.state.runner
    app_name: str = app.state.agent_app_name
    session = await runner.session_service.get_session(
        app_name=app_name, user_id=user_id, session_id=session_id
    )
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found.")

    pending_raw = session.state.get("pending_options") or []
    for item in pending_raw:
        opt = StoryBranchOption.model_validate(item)
        if opt.option_id == option_id:
            next_act = int(session.state.get("act_number", 0)) + 1
            return {
                "act_number": next_act,
                "option_id": opt.option_id,
                "genre": opt.genre,
                "headline": opt.headline,
                "chapter_text": opt.chapter_text,
            }
    raise HTTPException(status_code=404, detail="Option not found in current turn.")


@app.get("/api/game/state/{session_id}")
async def get_game_state(
    session_id: str, user_id: str = "local_player"
) -> dict[str, Any]:
    """Read persisted SQLite session state for browser refresh continuity."""
    runner: Runner = app.state.runner
    app_name: str = app.state.agent_app_name
    session = await runner.session_service.get_session(
        app_name=app_name, user_id=user_id, session_id=session_id
    )
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found.")

    state = session.state
    bible = (
        StoryBible.model_validate(state["story_bible"])
        if state.get("story_bible")
        else None
    )
    pending = [
        StoryBranchOption.model_validate(item)
        for item in (state.get("pending_options") or [])
    ]
    phase = state.get("phase", "idle")
    payload = GameTurnPayload(
        phase=(
            phase
            if phase
            in {
                "awaiting_seed_choice",
                "awaiting_branch_choice",
                "awaiting_finale_choice",
                "completed",
                "blocked",
                "idle",
            }
            else "idle"
        ),
        act_number=int(state.get("act_number", 0)),
        num_acts=int(state.get("num_acts", 4)),
        headline_choices=[
            HeadlineCard(
                option_id=o.option_id,
                genre=o.genre,
                headline=o.headline,
                is_finale=(phase == "awaiting_finale_choice"),
                news_spark=(
                    (o.news_spark.strip() or None)
                    if phase == "awaiting_seed_choice"
                    else None
                ),
            )
            for o in pending
        ],
        story_so_far=bible.chapters if bible else [],
        story_bible=bible,
        epilogue=state.get("epilogue"),
        open_loops_total=len(bible.open_loops) if bible else 0,
        open_loops_resolved=(
            sum(1 for loop in bible.open_loops if loop.status == "resolved")
            if bible
            else 0
        ),
    )
    return {"session_id": session_id, "payload": payload.model_dump()}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
