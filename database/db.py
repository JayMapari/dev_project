"""Database access for SQLite and PostgreSQL with shared SQLAlchemy Core logic.

SQLite remains the active store by default. PostgreSQL can be probed independently
with POSTGRES_DATABASE_URL and selected for application storage only after migration.
"""
from __future__ import annotations

import json
import uuid
import weakref
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Iterator
from urllib.parse import unquote

from sqlalchemy import (
    CheckConstraint, Column, ForeignKey, Index, Integer, MetaData, String,
    Table, Text, UniqueConstraint, create_engine, event, inspect, select, text,
)
from sqlalchemy.engine import Connection, Engine, make_url
from sqlalchemy.exc import IntegrityError

from config.settings import get_settings

metadata = MetaData()
_engines: weakref.WeakSet[Engine] = weakref.WeakSet()

users = Table(
    "users", metadata,
    Column("user_id", String, primary_key=True),
    Column("full_name", Text, nullable=False),
    Column("email", Text, nullable=False, unique=True),
    Column("password_hash", Text, nullable=False),
    Column("created_at", Text, nullable=False),
)
auth_sessions = Table(
    "auth_sessions", metadata,
    Column("token_hash", String, primary_key=True),
    Column("user_id", String, ForeignKey("users.user_id"), nullable=False),
    Column("expires_at", Text, nullable=False),
    Column("created_at", Text, nullable=False),
)
chat_conversations = Table(
    "chat_conversations", metadata,
    Column("conversation_id", String, primary_key=True),
    Column("owner_id", String, ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
    Column("title", String(120), nullable=False),
    Column("created_at", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
)
Index("chat_conversations_owner_updated", chat_conversations.c.owner_id, chat_conversations.c.updated_at.desc())
chat_messages = Table(
    "chat_messages", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("message_id", String, nullable=False, unique=True),
    Column("conversation_id", String, ForeignKey("chat_conversations.conversation_id", ondelete="CASCADE"), nullable=False),
    Column("role", String(16), nullable=False),
    Column("content", Text, nullable=False),
    Column("created_at", Text, nullable=False),
    CheckConstraint("role IN ('user','assistant')", name="chat_messages_role_valid"),
)
Index("chat_messages_conversation_order", chat_messages.c.conversation_id, chat_messages.c.id)
research_sessions = Table(
    "research_sessions", metadata,
    Column("research_id", String, primary_key=True),
    Column("query", Text, nullable=False),
    Column("depth", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("stage", Text, nullable=False),
    Column("payload", Text, nullable=False),
    Column("created_at", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
    Column("user_id", String, ForeignKey("users.user_id")),
)
research_events = Table(
    "research_events", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("research_id", String, ForeignKey("research_sessions.research_id"), nullable=False),
    Column("event", Text, nullable=False),
    Column("created_at", Text, nullable=False),
)
resources = Table(
    "resources", metadata,
    Column("resource_id", String, primary_key=True),
    Column("owner_id", String, ForeignKey("users.user_id"), nullable=False),
    Column("research_id", String, ForeignKey("research_sessions.research_id")),
    Column("original_filename", String(255), nullable=False),
    Column("mime_type", String(100), nullable=False),
    Column("file_size", Integer, nullable=False),
    Column("storage_location", Text, nullable=False, unique=True),
    Column("content_hash", String(64), nullable=False),
    Column("uploaded_at", Text, nullable=False),
    Column("processing_status", String(32), nullable=False, server_default="uploaded"),
    Column("processing_error", Text),
    UniqueConstraint("owner_id", "content_hash", name="resources_owner_content_hash"),
    CheckConstraint(
        "processing_status IN ('uploaded','processing','processed','partially_processed','failed')",
        name="resources_processing_status_valid",
    ),
)
Index("resources_owner_uploaded", resources.c.owner_id, resources.c.uploaded_at.desc())
Index("resources_owner_research", resources.c.owner_id, resources.c.research_id)
resource_extractions = Table(
    "resource_extractions", metadata,
    Column("resource_id", String, ForeignKey("resources.resource_id", ondelete="CASCADE"), primary_key=True),
    Column("owner_id", String, nullable=False),
    Column("engine", String(64), nullable=False),
    Column("engine_version", String(64), nullable=False),
    Column("extracted_data", Text, nullable=False),
    Column("processing_duration_ms", Integer, nullable=False),
    Column("completed_at", Text, nullable=False),
)
Index("resource_extractions_owner", resource_extractions.c.owner_id)
chat_resources = Table(
    "chat_resources", metadata,
    Column("conversation_id", String, ForeignKey("chat_conversations.conversation_id", ondelete="CASCADE"), primary_key=True),
    Column("resource_id", String, ForeignKey("resources.resource_id", ondelete="CASCADE"), primary_key=True),
    Column("owner_id", String, ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
    Column("attached_at", Text, nullable=False),
)
Index("chat_resources_owner", chat_resources.c.owner_id, chat_resources.c.conversation_id)


def _setting(name: str, fallback):
    """Tolerate lightweight settings doubles used by existing callers and tests."""
    return getattr(get_settings(), name, fallback)


def _backend_url() -> str:
    settings = get_settings()
    backend = getattr(settings, "database_backend", "sqlite")
    if backend == "sqlite":
        database = _db_path().as_posix()
        return make_url("sqlite:///").set(database=database).render_as_string(hide_password=False)
    if backend == "postgresql":
        url = getattr(settings, "postgres_database_url", "")
        if not url:
            raise ValueError("POSTGRES_DATABASE_URL is required for PostgreSQL storage")
        return url
    raise ValueError("DATABASE_BACKEND must be sqlite or postgresql")


def _db_path() -> Path:
    """Preserve the legacy SQLite path hook used by deployments and test fixtures."""
    url = get_settings().database_url
    if not url.startswith("sqlite:///"):
        raise ValueError("SQLite DATABASE_URL must use sqlite:///...")
    return Path(unquote(url.removeprefix("sqlite:///")))


def _normalized_url(url: str):
    parsed = make_url(url)
    if parsed.drivername in {"postgres", "postgresql"}:
        parsed = parsed.set(drivername="postgresql+psycopg")
    return parsed


@lru_cache(maxsize=8)
def _engine_for_url(
    url: str,
    pool_size: int,
    max_overflow: int,
    pool_timeout: float,
    pool_recycle: int,
    connect_timeout: int,
) -> Engine:
    """Create a pooled engine; credentials remain only in the parsed URL object."""
    parsed = _normalized_url(url)
    options = {
        "pool_pre_ping": True,
        "pool_size": pool_size,
        "max_overflow": max_overflow,
        "pool_timeout": pool_timeout,
        "pool_recycle": pool_recycle,
        "echo": False,
        "hide_parameters": True,
    }
    if parsed.drivername == "sqlite":
        options["connect_args"] = {
            "timeout": connect_timeout,
            "check_same_thread": False,
        }
        engine = create_engine(parsed, **options)
        _engines.add(engine)

        def configure_sqlite(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA busy_timeout = 10000")
            cursor.execute("PRAGMA foreign_keys = ON")
            cursor.close()

        event.listen(engine, "connect", configure_sqlite)
        return engine
    if parsed.drivername != "postgresql+psycopg":
        raise ValueError("DATABASE_URL must use SQLite or PostgreSQL with Psycopg 3")
    options["connect_args"] = {"connect_timeout": connect_timeout}
    engine = create_engine(parsed, **options)
    _engines.add(engine)
    return engine


def _engine(url: str) -> Engine:
    return _engine_for_url(
        url,
        int(_setting("database_pool_size", 5)),
        int(_setting("database_max_overflow", 5)),
        float(_setting("database_pool_timeout_seconds", 5)),
        int(_setting("database_pool_recycle_seconds", 1800)),
        int(_setting("database_connect_timeout_seconds", 5)),
    )


def active_engine() -> Engine:
    """Return the configured application store (SQLite unless explicitly migrated)."""
    return _engine(_backend_url())


def postgres_engine() -> Engine:
    """Return the separately configured PostgreSQL engine, if available."""
    url = getattr(get_settings(), "postgres_database_url", "")
    if not url:
        raise ValueError("POSTGRES_DATABASE_URL is not configured")
    return _engine(url)


def connect() -> Connection:
    """Open a short-lived connection; callers must close it with a context manager."""
    return active_engine().connect()


@contextmanager
def connection() -> Iterator[Connection]:
    """Yield a transaction-scoped connection and always return it to the pool."""
    with active_engine().begin() as db:
        yield db


def dispose_engines() -> None:
    """Close idle pooled connections, for application shutdown and isolated tests."""
    for engine in tuple(_engines):
        dispose = getattr(engine, "dispose", None)
        if dispose:
            dispose()


def reset_engines() -> None:
    """Dispose and clear cached engines (primarily used by tests)."""
    dispose_engines()
    _engines.clear()
    _engine_for_url.cache_clear()


def init_db() -> None:
    """Create active database tables and keep the legacy SQLite schema compatible."""
    engine = active_engine()
    metadata.create_all(engine)
    if engine.dialect.name == "sqlite":
        with engine.begin() as db:
            columns = {row["name"] for row in inspect(db).get_columns("research_sessions")}
            if "user_id" not in columns:
                db.execute(text("ALTER TABLE research_sessions ADD COLUMN user_id VARCHAR REFERENCES users(user_id)"))
            db.execute(text(
                "CREATE INDEX IF NOT EXISTS research_sessions_user_created "
                "ON research_sessions(user_id, created_at DESC)"
            ))
    else:
        with engine.begin() as db:
            db.execute(text(
                "CREATE INDEX IF NOT EXISTS research_sessions_user_created "
                "ON research_sessions(user_id, created_at DESC)"
            ))


def check_active_database() -> None:
    """Raise a generic database exception if the active connection cannot answer."""
    with active_engine().connect() as db:
        db.execute(text("SELECT 1"))


def postgres_health() -> dict[str, str]:
    """Check PostgreSQL authentication and pgvector without exposing connection details."""
    if not getattr(get_settings(), "postgres_database_url", ""):
        return {"status": "not_configured", "pgvector": "unverified", "role": "unverified"}
    try:
        with postgres_engine().connect() as db:
            db.execute(text("SELECT 1"))
            vector = db.execute(text(
                "SELECT extversion FROM pg_extension WHERE extname = 'vector'"
            )).scalar_one_or_none()
            is_superuser = db.execute(text(
                "SELECT rolsuper FROM pg_roles WHERE rolname = current_user"
            )).scalar_one_or_none()
        if vector is None:
            return {"status": "ready", "pgvector": "missing", "role": "restricted" if is_superuser is False else "elevated"}
        if is_superuser is not False:
            return {"status": "unavailable", "pgvector": "ready", "role": "elevated"}
        expected_user = getattr(get_settings(), "postgres_app_user", "")
        if expected_user and _normalized_url(get_settings().postgres_database_url).username != expected_user:
            return {"status": "unavailable", "pgvector": "ready", "role": "misconfigured"}
        return {"status": "ready", "pgvector": "ready", "role": "restricted"}
    except Exception:
        # Driver exceptions can contain hosts and account details; never return them.
        return {"status": "unavailable", "pgvector": "unverified", "role": "unverified"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _conversation_title(message: str) -> str:
    """Build a compact title from the first prompt without calling another model."""
    title = " ".join(message.strip().split())
    return title[:117] + "…" if len(title) > 120 else title


def _insert_chat_message(db: Connection, conversation_id: str, role: str, content: str, created_at: str) -> None:
    db.execute(chat_messages.insert().values(
        message_id=uuid.uuid4().hex,
        conversation_id=conversation_id,
        role=role,
        content=content,
        created_at=created_at,
    ))


def create_conversation_with_turn(
    conversation_id: str, owner_id: str, user_content: str, assistant_content: str,
    resource_ids: list[str] | None = None, max_resources: int = 5,
) -> dict:
    """Create a private conversation and persist its first completed turn atomically."""
    now = _now()
    with connection() as db:
        db.execute(chat_conversations.insert().values(
            conversation_id=conversation_id, owner_id=owner_id,
            title=_conversation_title(user_content), created_at=now, updated_at=now,
        ))
        _insert_chat_message(db, conversation_id, "user", user_content, now)
        _insert_chat_message(db, conversation_id, "assistant", assistant_content, now)
        if resource_ids:
            result = _attach_conversation_resources(db, conversation_id, owner_id, resource_ids, max_resources)
            if result != "ok":
                raise ValueError("Attached resources changed before the conversation was saved")
    return get_conversation(conversation_id, owner_id)


def create_empty_conversation(conversation_id: str, owner_id: str) -> dict:
    """Create an owned conversation before the first message when files need processing."""
    now = _now()
    with connection() as db:
        db.execute(chat_conversations.insert().values(
            conversation_id=conversation_id, owner_id=owner_id, title="New chat",
            created_at=now, updated_at=now,
        ))
    return get_conversation(conversation_id, owner_id)


def append_conversation_turn(
    conversation_id: str, owner_id: str, user_content: str, assistant_content: str,
) -> bool:
    """Append a completed turn only if this conversation belongs to the caller."""
    now = _now()
    with connection() as db:
        has_messages = db.execute(chat_messages.select().with_only_columns(
            chat_messages.c.id,
        ).where(chat_messages.c.conversation_id == conversation_id).limit(1)).first()
        changed = db.execute(chat_conversations.update().where(
            chat_conversations.c.conversation_id == conversation_id,
            chat_conversations.c.owner_id == owner_id,
        ).values(updated_at=now, **({"title": _conversation_title(user_content)} if not has_messages else {})))
        if changed.rowcount != 1:
            return False
        _insert_chat_message(db, conversation_id, "user", user_content, now)
        _insert_chat_message(db, conversation_id, "assistant", assistant_content, now)
    return True


def get_conversation(conversation_id: str, owner_id: str) -> dict | None:
    """Read one conversation and its messages after checking ownership in SQL."""
    with connect() as db:
        row = db.execute(chat_conversations.select().where(
            chat_conversations.c.conversation_id == conversation_id,
            chat_conversations.c.owner_id == owner_id,
        )).mappings().first()
        if row is None:
            return None
        result = dict(row)
        result["messages"] = [dict(item) for item in db.execute(chat_messages.select().where(
            chat_messages.c.conversation_id == conversation_id,
        ).order_by(chat_messages.c.id)).mappings()]
        return result


def list_conversations(owner_id: str, limit: int = 50) -> list[dict]:
    """List private conversation summaries, newest first, with a bounded result."""
    safe_limit = max(1, min(int(limit), 100))
    with connect() as db:
        rows = db.execute(chat_conversations.select().with_only_columns(
            chat_conversations.c.conversation_id,
            chat_conversations.c.title,
            chat_conversations.c.created_at,
            chat_conversations.c.updated_at,
        ).where(chat_conversations.c.owner_id == owner_id)
            .order_by(chat_conversations.c.updated_at.desc()).limit(safe_limit)).mappings()
        return [dict(row) for row in rows]


def _attach_conversation_resources(
    db: Connection, conversation_id: str, owner_id: str, resource_ids: list[str], max_resources: int,
) -> str:
    """Insert owned resource associations in an existing transaction."""
    identifiers = list(dict.fromkeys(resource_ids))
    if not identifiers:
        return "ok"
    conversation = db.execute(chat_conversations.select().with_only_columns(
        chat_conversations.c.conversation_id,
    ).where(
        chat_conversations.c.conversation_id == conversation_id,
        chat_conversations.c.owner_id == owner_id,
    )).first()
    if conversation is None:
        return "conversation_not_found"
    owned = set(db.execute(resources.select().with_only_columns(
        resources.c.resource_id,
    ).where(resources.c.owner_id == owner_id, resources.c.resource_id.in_(identifiers))).scalars())
    if owned != set(identifiers):
        return "resource_not_found"
    existing = set(db.execute(chat_resources.select().with_only_columns(
        chat_resources.c.resource_id,
    ).where(chat_resources.c.conversation_id == conversation_id,
            chat_resources.c.owner_id == owner_id)).scalars())
    if len(existing | owned) > max_resources:
        return "limit"
    now = _now()
    for resource_id in owned - existing:
        db.execute(chat_resources.insert().values(
            conversation_id=conversation_id, resource_id=resource_id,
            owner_id=owner_id, attached_at=now,
        ))
    return "ok"


def attach_conversation_resources(
    conversation_id: str, owner_id: str, resource_ids: list[str], max_resources: int = 5,
) -> str:
    """Attach only resources owned by this account; duplicate associations are harmless."""
    with connection() as db:
        return _attach_conversation_resources(db, conversation_id, owner_id, resource_ids, max_resources)


def list_conversation_resources(conversation_id: str, owner_id: str) -> list[dict]:
    """Return metadata and processing state for files attached to an owned chat."""
    with connect() as db:
        rows = db.execute(select(
            resources.c.resource_id, resources.c.original_filename, resources.c.mime_type,
            resources.c.file_size, resources.c.uploaded_at, resources.c.processing_status,
            resources.c.processing_error, chat_resources.c.attached_at,
        ).select_from(chat_resources.join(
            resources, chat_resources.c.resource_id == resources.c.resource_id,
        )).where(
            chat_resources.c.conversation_id == conversation_id,
            chat_resources.c.owner_id == owner_id,
            resources.c.owner_id == owner_id,
        ).order_by(chat_resources.c.attached_at, resources.c.resource_id)).mappings()
        return [dict(row) for row in rows]


def conversation_resource_context(conversation_id: str, owner_id: str) -> list[dict]:
    """Return owned OCR data for model context without exposing storage paths."""
    with connect() as db:
        rows = db.execute(select(
            resources.c.resource_id, resources.c.original_filename, resources.c.mime_type,
            resources.c.processing_status, resource_extractions.c.extracted_data,
        ).select_from(chat_resources.join(
            resources, chat_resources.c.resource_id == resources.c.resource_id,
        ).outerjoin(resource_extractions,
            (resource_extractions.c.resource_id == resources.c.resource_id)
            & (resource_extractions.c.owner_id == owner_id),
        )).where(
            chat_resources.c.conversation_id == conversation_id,
            chat_resources.c.owner_id == owner_id,
            resources.c.owner_id == owner_id,
        ).order_by(chat_resources.c.attached_at, resources.c.resource_id)).mappings()
        result = []
        for row in rows:
            item = dict(row)
            serialized = item.pop("extracted_data", None)
            item["data"] = json.loads(serialized) if serialized is not None else None
            result.append(item)
        return result


def detach_conversation_resource(conversation_id: str, owner_id: str, resource_id: str) -> bool:
    """Detach a source from one owned chat without deleting the user's file."""
    with connection() as db:
        changed = db.execute(chat_resources.delete().where(
            chat_resources.c.conversation_id == conversation_id,
            chat_resources.c.owner_id == owner_id,
            chat_resources.c.resource_id == resource_id,
        ))
        return changed.rowcount > 0


def create_session(research_id: str, query: str, depth: str, user_id: str | None = None) -> None:
    """Persist a queued research session."""
    now = _now()
    with connection() as db:
        db.execute(text(
            "INSERT INTO research_sessions "
            "(research_id,query,depth,status,stage,payload,created_at,updated_at,user_id) "
            "VALUES (:research_id,:query,:depth,:status,:stage,:payload,:created_at,:updated_at,:user_id)"
        ), {"research_id": research_id, "query": query, "depth": depth, "status": "queued",
            "stage": "queued", "payload": "{}", "created_at": now, "updated_at": now,
            "user_id": user_id})
        db.execute(text(
            "INSERT INTO research_events(research_id,event,created_at) "
            "VALUES (:research_id,:event,:created_at)"
        ), {"research_id": research_id, "event": "queued", "created_at": now})


def update_session(research_id: str, *, status: str, stage: str, payload: dict) -> None:
    """Update session state and append a compact execution event."""
    now = _now()
    safe_payload = json.dumps(payload, ensure_ascii=False, default=str)
    with connection() as db:
        db.execute(text(
            "UPDATE research_sessions SET status=:status, stage=:stage, payload=:payload, "
            "updated_at=:updated_at WHERE research_id=:research_id"
        ), {"status": status, "stage": stage, "payload": safe_payload,
            "updated_at": now, "research_id": research_id})
        db.execute(text(
            "INSERT INTO research_events(research_id,event,created_at) "
            "VALUES (:research_id,:event,:created_at)"
        ), {"research_id": research_id, "event": stage, "created_at": now})


def queue_report_retry(research_id: str, updated_at: str, agent: str) -> bool:
    """Claim the failed snapshot once, even if two dashboards click Retry."""
    now = _now()
    with connection() as db:
        changed = db.execute(text(
            "UPDATE research_sessions SET status='queued',stage=:stage,updated_at=:now "
            "WHERE research_id=:research_id AND status='failed' AND updated_at=:updated_at"
        ), {"stage": agent, "now": now, "research_id": research_id, "updated_at": updated_at})
        if not changed.rowcount:
            return False
        db.execute(text(
            "INSERT INTO research_events(research_id,event,created_at) "
            "VALUES (:research_id,:event,:created_at)"
        ), {"research_id": research_id, "event": "retry_" + agent, "created_at": now})
        return True


def queue_paper_regeneration(research_id: str, updated_at: str, status: str = "completed") -> bool:
    """Claim one regeneration from a completed or reviewer-failed paper snapshot."""
    if status not in {"completed", "failed"}:
        return False
    now = _now()
    with connection() as db:
        changed = db.execute(text(
            "UPDATE research_sessions SET status='queued',stage='paper_writer',updated_at=:now "
            "WHERE research_id=:research_id AND status=:status AND updated_at=:updated_at"
        ), {"now": now, "research_id": research_id, "status": status, "updated_at": updated_at})
        if not changed.rowcount:
            return False
        db.execute(text(
            "INSERT INTO research_events(research_id,event,created_at) "
            "VALUES (:research_id,:event,:created_at)"
        ), {"research_id": research_id, "event": "regenerate_paper", "created_at": now})
        return True


def get_session(research_id: str, user_id: str | None = None) -> dict | None:
    """Return a serialized session with decoded result payload."""
    with connect() as db:
        if user_id is None:
            row = db.execute(text("SELECT * FROM research_sessions WHERE research_id=:research_id"),
                             {"research_id": research_id}).mappings().first()
        else:
            row = db.execute(text(
                "SELECT * FROM research_sessions WHERE research_id=:research_id "
                "AND (user_id=:user_id OR user_id IS NULL)"
            ), {"research_id": research_id, "user_id": user_id}).mappings().first()
        if row is None:
            return None
        result = dict(row)
        result["payload"] = json.loads(result["payload"])
        result["events"] = [dict(item) for item in db.execute(text(
            "SELECT event,created_at FROM research_events WHERE research_id=:research_id ORDER BY id"
        ), {"research_id": research_id}).mappings()]
        return result


def create_user(user_id: str, full_name: str, email: str, password_hash: str) -> dict | None:
    """Insert an account. Returns None when the email is already registered."""
    try:
        with connection() as db:
            db.execute(text(
                "INSERT INTO users (user_id,full_name,email,password_hash,created_at) "
                "VALUES (:user_id,:full_name,:email,:password_hash,:created_at)"
            ), {"user_id": user_id, "full_name": full_name, "email": email,
                "password_hash": password_hash, "created_at": _now()})
    except IntegrityError:
        return None
    return {"user_id": user_id, "full_name": full_name, "email": email}


def get_user_by_email(email: str) -> dict | None:
    """Look up a user by normalized email."""
    with connection() as db:
        row = db.execute(text("SELECT * FROM users WHERE email=:email"),
                         {"email": email}).mappings().first()
        return dict(row) if row else None


def create_auth_session(token_hash: str, user_id: str, expires_at: str) -> None:
    """Persist a hashed browser session token."""
    with connection() as db:
        db.execute(text(
            "INSERT INTO auth_sessions (token_hash,user_id,expires_at,created_at) "
            "VALUES (:token_hash,:user_id,:expires_at,:created_at)"
        ), {"token_hash": token_hash, "user_id": user_id,
            "expires_at": expires_at, "created_at": _now()})


def get_user_by_token(token_hash: str) -> dict | None:
    """Return the account for a live session token, ignoring expired rows."""
    now = _now()
    with connection() as db:
        row = db.execute(text(
            "SELECT u.user_id, u.full_name, u.email FROM auth_sessions s "
            "JOIN users u ON u.user_id = s.user_id "
            "WHERE s.token_hash=:token_hash AND s.expires_at>:now"
        ), {"token_hash": token_hash, "now": now}).mappings().first()
        return dict(row) if row else None


def delete_auth_session(token_hash: str) -> None:
    """Invalidate one browser session."""
    with connection() as db:
        db.execute(text("DELETE FROM auth_sessions WHERE token_hash=:token_hash"),
                   {"token_hash": token_hash})


def list_sessions(limit: int = 50, user_id: str | None = None) -> list[dict]:
    """Return newest session summaries, capped to protect API callers."""
    safe_limit = max(1, min(limit, 100))
    with connect() as db:
        if user_id is None:
            rows = db.execute(text(
                "SELECT research_id,query,depth,status,stage,created_at,updated_at "
                "FROM research_sessions ORDER BY created_at DESC LIMIT :limit"
            ), {"limit": safe_limit}).mappings()
        else:
            rows = db.execute(text(
                "SELECT research_id,query,depth,status,stage,created_at,updated_at "
                "FROM research_sessions WHERE user_id=:user_id OR user_id IS NULL "
                "ORDER BY created_at DESC LIMIT :limit"
            ), {"user_id": user_id, "limit": safe_limit}).mappings()
        return [dict(row) for row in rows]


def owns_research_session(research_id: str, user_id: str) -> bool:
    """Strict ownership check for attaching private resources to a research session."""
    with connect() as db:
        return db.execute(text(
            "SELECT 1 FROM research_sessions WHERE research_id=:research_id AND user_id=:user_id"
        ), {"research_id": research_id, "user_id": user_id}).first() is not None


def create_resources(rows: list[dict]) -> None:
    """Insert resource metadata in one transaction; file bytes stay in object storage."""
    if not rows:
        return
    statement = text(
        "INSERT INTO resources (resource_id,owner_id,research_id,original_filename,mime_type,file_size,"
        "storage_location,content_hash,uploaded_at,processing_status,processing_error) VALUES "
        "(:resource_id,:owner_id,:research_id,:original_filename,:mime_type,:file_size,:storage_location,"
        ":content_hash,:uploaded_at,:processing_status,:processing_error)"
    )
    with connection() as db:
        db.execute(statement, rows)


def get_resource_for_owner(resource_id: str, owner_id: str) -> dict | None:
    """Return metadata only when the requesting account owns the resource."""
    with connect() as db:
        row = db.execute(text(
            "SELECT * FROM resources WHERE resource_id=:resource_id AND owner_id=:owner_id"
        ), {"resource_id": resource_id, "owner_id": owner_id}).mappings().first()
        return dict(row) if row else None


def get_resource_by_hash(owner_id: str, content_hash: str) -> dict | None:
    """Find an identical resource inside one user's private scope."""
    with connect() as db:
        row = db.execute(text(
            "SELECT * FROM resources WHERE owner_id=:owner_id AND content_hash=:content_hash"
        ), {"owner_id": owner_id, "content_hash": content_hash}).mappings().first()
        return dict(row) if row else None


def list_resources(
    owner_id: str, *, research_id: str | None = None, limit: int = 50, offset: int = 0,
) -> list[dict]:
    """List only caller-owned resources, with bounded pagination."""
    safe_limit = max(1, min(int(limit), 100))
    safe_offset = max(0, int(offset))
    query = "SELECT * FROM resources WHERE owner_id=:owner_id"
    values: dict = {"owner_id": owner_id, "limit": safe_limit, "offset": safe_offset}
    if research_id is not None:
        query += " AND research_id=:research_id"
        values["research_id"] = research_id
    query += " ORDER BY uploaded_at DESC LIMIT :limit OFFSET :offset"
    with connect() as db:
        return [dict(row) for row in db.execute(text(query), values).mappings()]


def associate_resource(resource_id: str, owner_id: str, research_id: str | None) -> bool:
    """Associate or disassociate a resource without crossing ownership boundaries."""
    with connection() as db:
        changed = db.execute(text(
            "UPDATE resources SET research_id=:research_id "
            "WHERE resource_id=:resource_id AND owner_id=:owner_id"
        ), {"research_id": research_id, "resource_id": resource_id, "owner_id": owner_id})
        return changed.rowcount > 0


def delete_resource(resource_id: str, owner_id: str) -> str | None:
    """Delete owned metadata and return its private storage key for file removal."""
    with connection() as db:
        row = db.execute(text(
            "SELECT storage_location FROM resources WHERE resource_id=:resource_id AND owner_id=:owner_id"
        ), {"resource_id": resource_id, "owner_id": owner_id}).mappings().first()
        if row is None:
            return None
        db.execute(text(
            "DELETE FROM resources WHERE resource_id=:resource_id AND owner_id=:owner_id"
        ), {"resource_id": resource_id, "owner_id": owner_id})
        return row["storage_location"]


def set_resource_status(
    resource_id: str,
    owner_id: str,
    status: str,
    processing_error: str | None = None,
) -> bool:
    """Update a future processor's state using the database's constrained enum."""
    with connection() as db:
        changed = db.execute(text(
            "UPDATE resources SET processing_status=:status, processing_error=:error "
            "WHERE resource_id=:resource_id AND owner_id=:owner_id"
        ), {"status": status, "error": processing_error,
            "resource_id": resource_id, "owner_id": owner_id})
        return changed.rowcount > 0


def claim_resource_retry(resource_id: str, owner_id: str) -> dict | None:
    """Atomically move an owned failed extraction back to the upload queue."""
    with connection() as db:
        changed = db.execute(text(
            "UPDATE resources SET processing_status='uploaded',processing_error=NULL "
            "WHERE resource_id=:resource_id AND owner_id=:owner_id AND processing_status='failed'"
        ), {"resource_id": resource_id, "owner_id": owner_id})
        if changed.rowcount != 1:
            return None
        row = db.execute(text(
            "SELECT * FROM resources WHERE resource_id=:resource_id AND owner_id=:owner_id"
        ), {"resource_id": resource_id, "owner_id": owner_id}).mappings().first()
        return dict(row) if row else None


def list_pending_resources(limit: int = 32) -> list[dict]:
    """Return a bounded set of uploads interrupted before extraction completed."""
    safe_limit = max(1, min(int(limit), 256))
    with connect() as db:
        rows = db.execute(text(
            "SELECT resource_id,owner_id,storage_location,mime_type,processing_status "
            "FROM resources WHERE processing_status IN ('uploaded','processing') "
            "ORDER BY uploaded_at LIMIT :limit"
        ), {"limit": safe_limit}).mappings()
        return [dict(row) for row in rows]


def save_resource_extraction(
    resource_id: str,
    owner_id: str,
    *,
    data: dict,
    engine: str,
    engine_version: str,
    processing_duration_ms: int,
    completed_at: str,
) -> bool:
    """Replace an extraction only while its resource still belongs to this owner."""
    with connection() as db:
        owned = db.execute(text(
            "SELECT 1 FROM resources WHERE resource_id=:resource_id AND owner_id=:owner_id"
        ), {"resource_id": resource_id, "owner_id": owner_id}).first()
        if owned is None:
            return False
        db.execute(text("DELETE FROM resource_extractions WHERE resource_id=:resource_id"),
                   {"resource_id": resource_id})
        db.execute(text(
            "INSERT INTO resource_extractions (resource_id,owner_id,engine,engine_version,"
            "extracted_data,processing_duration_ms,completed_at) VALUES "
            "(:resource_id,:owner_id,:engine,:engine_version,:extracted_data,:duration,:completed_at)"
        ), {
            "resource_id": resource_id,
            "owner_id": owner_id,
            "engine": engine,
            "engine_version": engine_version,
            "extracted_data": json.dumps(data, ensure_ascii=False, separators=(",", ":")),
            "duration": max(0, int(processing_duration_ms)),
            "completed_at": completed_at,
        })
        return True


def get_resource_extraction(resource_id: str, owner_id: str) -> dict | None:
    """Return derived text only when the authenticated owner still owns its source."""
    with connect() as db:
        row = db.execute(text(
            "SELECT e.engine,e.engine_version,e.extracted_data,e.processing_duration_ms,e.completed_at "
            "FROM resource_extractions e JOIN resources r ON r.resource_id=e.resource_id "
            "WHERE e.resource_id=:resource_id AND e.owner_id=:owner_id AND r.owner_id=:owner_id"
        ), {"resource_id": resource_id, "owner_id": owner_id}).mappings().first()
        if row is None:
            return None
        result = dict(row)
        result["data"] = json.loads(result.pop("extracted_data"))
        return result
