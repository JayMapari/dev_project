"""Environment-backed application settings."""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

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
    app_timezone: str = "Asia/Kolkata"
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
    database_backend: str = "sqlite"
    postgres_database_url: str = ""
    postgres_app_user: str = ""
    database_pool_size: int = 5
    database_max_overflow: int = 5
    database_pool_timeout_seconds: float = 5
    database_pool_recycle_seconds: int = 1800
    database_connect_timeout_seconds: int = 5
    resource_storage_path: str = "storage/resources"
    resource_max_file_size_mb: int = 20
    resource_max_attachments: int = 5
    resource_max_image_dimension: int = 10000
    resource_max_image_pixels: int = 40000000
    resource_max_pdf_pages: int = 500
    resource_uploads_per_minute: int = 10
    resource_ocr_enabled: bool = True
    resource_ocr_max_pages: int = 30
    resource_ocr_timeout_seconds: float = 120
    resource_ocr_concurrency: int = 1
    resource_ocr_queue_size: int = 8
    resource_ocr_max_output_chars: int = 1000000
    resource_ocr_language: str = "en"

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
    backend = os.getenv("DATABASE_BACKEND", "sqlite").strip().lower()
    if backend not in {"sqlite", "postgresql"}:
        raise ValueError("DATABASE_BACKEND must be sqlite or postgresql")
    if backend == "postgresql" and not os.getenv("POSTGRES_DATABASE_URL", "").strip():
        raise ValueError("POSTGRES_DATABASE_URL is required when DATABASE_BACKEND=postgresql")
    try:
        pool_size = int(os.getenv("DATABASE_POOL_SIZE", "5"))
        max_overflow = int(os.getenv("DATABASE_MAX_OVERFLOW", "5"))
        pool_recycle = int(os.getenv("DATABASE_POOL_RECYCLE_SECONDS", "1800"))
        connect_timeout = int(os.getenv("DATABASE_CONNECT_TIMEOUT_SECONDS", "5"))
        pool_timeout = float(os.getenv("DATABASE_POOL_TIMEOUT_SECONDS", "5"))
    except ValueError:
        raise ValueError("Database pool and timeout settings must be numeric") from None
    if not 1 <= pool_size <= 50:
        raise ValueError("DATABASE_POOL_SIZE must be between 1 and 50")
    if not 0 <= max_overflow <= 100:
        raise ValueError("DATABASE_MAX_OVERFLOW must be between 0 and 100")
    if pool_timeout <= 0 or pool_timeout > 120:
        raise ValueError("DATABASE_POOL_TIMEOUT_SECONDS must be greater than 0 and at most 120")
    if not 1 <= pool_recycle <= 86400:
        raise ValueError("DATABASE_POOL_RECYCLE_SECONDS must be between 1 and 86400")
    if not 1 <= connect_timeout <= 120:
        raise ValueError("DATABASE_CONNECT_TIMEOUT_SECONDS must be between 1 and 120")
    return Settings(
        gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
        tavily_api_key=os.getenv("TAVILY_API_KEY", ""),
        database_url=os.getenv("DATABASE_URL", f"sqlite:///{default_db.as_posix()}"),
        chroma_db_path=os.getenv("CHROMA_DB_PATH", "storage/chroma"),
        model_name=os.getenv("MODEL_NAME", "gemini-3.8-flash"),
        app_timezone=_app_timezone(),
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
        database_backend=backend,
        postgres_database_url=os.getenv("POSTGRES_DATABASE_URL", "").strip(),
        postgres_app_user=os.getenv("POSTGRES_APP_USER", "").strip(),
        database_pool_size=pool_size,
        database_max_overflow=max_overflow,
        database_pool_timeout_seconds=pool_timeout,
        database_pool_recycle_seconds=pool_recycle,
        database_connect_timeout_seconds=connect_timeout,
        resource_storage_path=os.getenv("RESOURCE_STORAGE_PATH", "storage/resources"),
        resource_max_file_size_mb=int(_limit("RESOURCE_MAX_FILE_SIZE_MB", 20, 200)),
        resource_max_attachments=int(_limit("RESOURCE_MAX_ATTACHMENTS", 5, 20)),
        resource_max_image_dimension=int(_limit("RESOURCE_MAX_IMAGE_DIMENSION", 10000, 50000)),
        resource_max_image_pixels=int(_limit("RESOURCE_MAX_IMAGE_PIXELS", 40000000, 200000000)),
        resource_max_pdf_pages=int(_limit("RESOURCE_MAX_PDF_PAGES", 500, 10000)),
        resource_uploads_per_minute=int(_limit("RESOURCE_UPLOADS_PER_MINUTE", 10, 60)),
        resource_ocr_enabled=_flag("RESOURCE_OCR_ENABLED", "true"),
        resource_ocr_max_pages=int(_limit("RESOURCE_OCR_MAX_PAGES", 30, 500)),
        resource_ocr_timeout_seconds=_limit("RESOURCE_OCR_TIMEOUT_SECONDS", 120, 600, seconds=True),
        resource_ocr_concurrency=int(_limit("RESOURCE_OCR_CONCURRENCY", 1, 2)),
        resource_ocr_queue_size=int(_limit("RESOURCE_OCR_QUEUE_SIZE", 8, 128)),
        resource_ocr_max_output_chars=int(_limit("RESOURCE_OCR_MAX_OUTPUT_CHARS", 1000000, 5000000)),
        resource_ocr_language=os.getenv("RESOURCE_OCR_LANGUAGE", "en").strip() or "en",
    )


def _app_timezone() -> str:
    name = os.getenv("APP_TIMEZONE", "Asia/Kolkata").strip() or "Asia/Kolkata"
    try:
        ZoneInfo(name)
    except ZoneInfoNotFoundError:
        raise ValueError("APP_TIMEZONE must be a valid IANA timezone") from None
    return name
