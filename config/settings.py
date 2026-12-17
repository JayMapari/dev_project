"""Environment-backed application settings."""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # Keep non-LLM utilities usable before dependencies are installed.
    pass


def _flag(name: str, default: str) -> bool:
    value = os.getenv(name, default).strip().lower()
    if value not in {"true", "1", "yes", "on", "false", "0", "no", "off"}:
        raise ValueError(f"{name} must be true or false")
    return value in {"true", "1", "yes", "on"}


def _limit(name: str, default: int, maximum: int, *, seconds: bool = False):
    try:
        value = (float if seconds else int)(os.getenv(name, str(default)))
    except ValueError:
        raise ValueError(f"{name} must be numeric") from None
    if not 0 < value <= maximum:
        raise ValueError(f"{name} must be positive and at most {maximum}")
    return value


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str
    tavily_api_key: str
    database_url: str
    chroma_db_path: str
    model_name: str
    parallel_research_enabled: bool = True
    max_parallel_research_tasks: int = 3
    source_credibility_enabled: bool = True
    source_credibility_llm_enabled: bool = False
    source_credibility_min_score: int = 60
    source_credibility_weights: tuple[int, ...] = (25, 25, 25, 15, 10)
    content_extraction_enabled: bool = True
    extraction_max_concurrency: int = 5
    extraction_max_pages: int = 10
    extraction_timeout_seconds: float = 5
    extraction_budget_seconds: float = 12

    @property
    def research_concurrency(self) -> int:
        return self.max_parallel_research_tasks if self.parallel_research_enabled else 1


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Read environment variables once; credentials are never logged or returned."""
    default_db = Path("storage/research.db")
    try:
        threshold = int(os.getenv("SOURCE_CREDIBILITY_MIN_SCORE", "60"))
        weights = tuple(int(w) for w in os.getenv("SOURCE_CREDIBILITY_WEIGHTS", "25,25,25,15,10").split(","))
    except ValueError:
        raise ValueError("SOURCE_CREDIBILITY_MIN_SCORE and SOURCE_CREDIBILITY_WEIGHTS require integers") from None
    if not 0 <= threshold <= 100:
        raise ValueError("SOURCE_CREDIBILITY_MIN_SCORE must be between 0 and 100")
    if len(weights) != 5 or min(weights) < 0 or sum(weights) != 100:
        raise ValueError("SOURCE_CREDIBILITY_WEIGHTS must contain five nonnegative percentages totaling 100")
    try:
        limit = int(os.getenv("MAX_PARALLEL_RESEARCH_TASKS", "3"))
    except ValueError:
        raise ValueError("MAX_PARALLEL_RESEARCH_TASKS must be a positive integer") from None
    if limit < 1:
        raise ValueError("MAX_PARALLEL_RESEARCH_TASKS must be a positive integer")
    return Settings(
        gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
        tavily_api_key=os.getenv("TAVILY_API_KEY", ""),
        database_url=os.getenv("DATABASE_URL", f"sqlite:///{default_db.as_posix()}"),
        chroma_db_path=os.getenv("CHROMA_DB_PATH", "storage/chroma"),
        model_name=os.getenv("MODEL_NAME", "gemini-3.8-flash"),
        parallel_research_enabled=_flag("PARALLEL_RESEARCH_ENABLED", "true"),
        max_parallel_research_tasks=limit,
        source_credibility_enabled=_flag("SOURCE_CREDIBILITY_ENABLED", "true"),
        source_credibility_llm_enabled=_flag("SOURCE_CREDIBILITY_LLM_ENABLED", "false"),
        source_credibility_min_score=threshold,
        source_credibility_weights=weights,
        content_extraction_enabled=_flag("CONTENT_EXTRACTION_ENABLED", "true"),
        extraction_max_concurrency=_limit("EXTRACTION_MAX_CONCURRENCY", 5, 32),
        extraction_max_pages=_limit("EXTRACTION_MAX_PAGES", 10, 100),
        extraction_timeout_seconds=_limit("EXTRACTION_TIMEOUT_SECONDS", 5, 60, seconds=True),
        extraction_budget_seconds=_limit("EXTRACTION_BUDGET_SECONDS", 12, 120, seconds=True),
    )
