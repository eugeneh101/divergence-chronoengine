"""Runtime configuration for Divergence ChronoEngine."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    return int(raw) if raw else default


@dataclass(frozen=True)
class EngineSettings:
    """Centralized settings loaded from environment variables."""

    model: str
    genres: tuple[str, ...]
    max_parallel_workers: int
    default_num_acts: int
    fallback_trends_path: Path
    llm_timeout_ms: int
    max_games_per_minute: int
    max_choose_turns_per_minute: int


def configure_auth_mode() -> None:
    """Use AI Studio when GEMINI_API_KEY is set, else default to GCP ADC."""
    load_dotenv()
    if os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"):
        os.environ.pop("GOOGLE_GENAI_USE_ENTERPRISE", None)
        os.environ.pop("GOOGLE_GENAI_USE_VERTEXAI", None)
    else:
        os.environ.setdefault("GOOGLE_GENAI_USE_ENTERPRISE", "true")
        os.environ.setdefault("GOOGLE_CLOUD_LOCATION", "global")


def _require_env(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise ValueError(f"Missing required environment variable '{name}' in .env")
    return value


def get_settings() -> EngineSettings:
    """Read current settings from environment."""
    load_dotenv()
    model = os.getenv("MODEL") or _require_env("FAST_MODEL")
    raw_genres = _require_env("GENRES")
    genres = tuple(g.strip() for g in raw_genres.split(",") if g.strip())
    if len(genres) < 4:
        raise ValueError(
            "GENRES in .env must contain at least 4 comma-separated genres"
        )

    return EngineSettings(
        model=model,
        genres=genres,
        max_parallel_workers=_env_int("MAX_PARALLEL_WORKERS", 4),
        default_num_acts=_env_int("DEFAULT_NUM_ACTS", 4),
        fallback_trends_path=Path(__file__).resolve().parent / "fallback_trends.json",
        llm_timeout_ms=_env_int("LLM_TIMEOUT_MS", 90_000),
        max_games_per_minute=_env_int("MAX_GAMES_PER_MINUTE", 10),
        max_choose_turns_per_minute=_env_int("MAX_CHOOSE_TURNS_PER_MINUTE", 10),
    )
