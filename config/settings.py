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


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str
    tavily_api_key: str
    database_url: str
    chroma_db_path: str
    model_name: str


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Read environment variables once; credentials are never logged or returned."""
    default_db = Path("storage/research.db")
    return Settings(
        gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
        tavily_api_key=os.getenv("TAVILY_API_KEY", ""),
        database_url=os.getenv("DATABASE_URL", f"sqlite:///{default_db.as_posix()}"),
        chroma_db_path=os.getenv("CHROMA_DB_PATH", "storage/chroma"),
        model_name=os.getenv("MODEL_NAME", "gemini-3.8-flash"),
    )
