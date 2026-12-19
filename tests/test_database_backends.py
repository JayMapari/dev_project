"""Database backend tests; live PostgreSQL checks run from the API container."""
from __future__ import annotations

import os
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine as sqlalchemy_create_engine, inspect, text

from config.settings import get_settings
from database import db


@pytest.fixture(autouse=True)
def clear_database_engines():
    get_settings.cache_clear()
    db.reset_engines()
    yield
    db.reset_engines()
    get_settings.cache_clear()


def configure_sqlite(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_BACKEND", "sqlite")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'app.db').as_posix()}")
    monkeypatch.setenv("DATABASE_POOL_SIZE", "3")
    monkeypatch.setenv("DATABASE_MAX_OVERFLOW", "2")
    monkeypatch.setenv("DATABASE_POOL_TIMEOUT_SECONDS", "4")
    monkeypatch.setenv("DATABASE_POOL_RECYCLE_SECONDS", "900")
    monkeypatch.setenv("DATABASE_CONNECT_TIMEOUT_SECONDS", "6")
    get_settings.cache_clear()


def test_sqlite_remains_active_and_preserves_auth_and_research_storage(tmp_path, monkeypatch):
    configure_sqlite(monkeypatch, tmp_path)
    monkeypatch.setenv("POSTGRES_DATABASE_URL", "postgresql://future:unused@postgres/research")
    get_settings.cache_clear()
    db.init_db()
    db.create_user("u1", "Ada", "ada@example.test", "hash")
    db.create_auth_session("token-hash", "u1", "2999-01-01T00:00:00+00:00")
    db.create_session("r1", "Research query", "brief", "u1")
    db.update_session("r1", status="completed", stage="completed", payload={"answer": "kept"})

    assert db.get_user_by_email("ada@example.test")["user_id"] == "u1"
    assert db.get_user_by_token("token-hash")["email"] == "ada@example.test"
    session = db.get_session("r1", "u1")
    assert session["payload"] == {"answer": "kept"}
    assert [event["event"] for event in session["events"]] == ["queued", "completed"]
    assert db.list_sessions(user_id="u1")[0]["research_id"] == "r1"
    assert get_settings().database_backend == "sqlite"


def test_pooling_timeouts_stale_connection_options_and_session_lifecycle(tmp_path, monkeypatch):
    configure_sqlite(monkeypatch, tmp_path)
    engine = db.active_engine()
    assert engine.pool._pre_ping is True
    assert engine.pool._recycle == 900
    assert engine.pool._timeout == 4
    assert engine.pool.size() == 3
    assert engine.pool._max_overflow == 2

    with db.connection() as connection:
        assert connection.execute(text("SELECT 1")).scalar_one() == 1
    assert connection.closed


def test_legacy_sqlite_user_id_column_is_added_without_recreating_history(tmp_path, monkeypatch):
    configure_sqlite(monkeypatch, tmp_path)
    legacy = sqlalchemy_create_engine(get_settings().database_url)
    with legacy.begin() as connection:
        connection.execute(text("CREATE TABLE users (user_id TEXT PRIMARY KEY, full_name TEXT NOT NULL, email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL, created_at TEXT NOT NULL)"))
        connection.execute(text("CREATE TABLE research_sessions (research_id TEXT PRIMARY KEY, query TEXT NOT NULL, depth TEXT NOT NULL, status TEXT NOT NULL, stage TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"))
        connection.execute(text("CREATE TABLE research_events (id INTEGER PRIMARY KEY AUTOINCREMENT, research_id TEXT NOT NULL, event TEXT NOT NULL, created_at TEXT NOT NULL)"))
        connection.execute(text("INSERT INTO research_sessions VALUES ('old','query','brief','completed','completed','{}','2024','2024')"))
    legacy.dispose()

    db.init_db()
    with db.connect() as connection:
        columns = {row["name"] for row in inspect(connection).get_columns("research_sessions")}
        assert "user_id" in columns
        assert connection.execute(text("SELECT research_id FROM research_sessions")).scalar_one() == "old"


def test_postgres_urls_use_psycopg3_and_configured_pool(monkeypatch):
    captured = {}

    class FakeEngine:
        pass

    def fake_create_engine(url, **kwargs):
        captured["url"] = url
        captured["kwargs"] = kwargs
        return FakeEngine()

    monkeypatch.setattr(db, "create_engine", fake_create_engine)
    db._engine_for_url.cache_clear()
    db._engine_for_url("postgresql://app:secret@postgres/research", 7, 4, 8, 1200, 3)
    assert captured["url"].drivername == "postgresql+psycopg"
    assert "secret" not in str(captured["url"])
    assert captured["kwargs"]["pool_size"] == 7
    assert captured["kwargs"]["max_overflow"] == 4
    assert captured["kwargs"]["pool_timeout"] == 8
    assert captured["kwargs"]["pool_recycle"] == 1200
    assert captured["kwargs"]["pool_pre_ping"] is True
    assert captured["kwargs"]["connect_args"] == {"connect_timeout": 3}


class FakeResult:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class FakeConnection:
    def __init__(self, vector="0.8.0", superuser=False, error=None):
        self.vector = vector
        self.superuser = superuser
        self.error = error

    def __enter__(self):
        if self.error:
            raise self.error
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, query):
        sql = str(query)
        if "pg_extension" in sql:
            return FakeResult(self.vector)
        if "pg_roles" in sql:
            return FakeResult(self.superuser)
        return FakeResult(1)


class FakeEngine:
    def __init__(self, connection):
        self.connection = connection

    def connect(self):
        return self.connection


def _postgres_settings(url="postgresql://app:private-secret@postgres/research", app_user="app"):
    return SimpleNamespace(postgres_database_url=url, postgres_app_user=app_user)


def test_postgres_health_checks_authentication_pgvector_and_restricted_role(monkeypatch):
    monkeypatch.setattr(db, "get_settings", lambda: _postgres_settings())
    monkeypatch.setattr(db, "postgres_engine", lambda: FakeEngine(FakeConnection()))
    assert db.postgres_health() == {"status": "ready", "pgvector": "ready", "role": "restricted"}


@pytest.mark.parametrize("connection", [
    FakeConnection(error=RuntimeError("password=do-not-return")),
    FakeConnection(vector=None),
    FakeConnection(superuser=True),
])
def test_postgres_health_reports_invalid_auth_unavailable_extension_and_elevated_role(monkeypatch, connection):
    monkeypatch.setattr(db, "get_settings", lambda: _postgres_settings())
    monkeypatch.setattr(db, "postgres_engine", lambda: FakeEngine(connection))
    result = db.postgres_health()
    assert "do-not-return" not in str(result)
    assert result["status"] != "ready" or result["pgvector"] != "ready" or result["role"] != "restricted"


def test_postgres_health_rejects_url_username_mismatch(monkeypatch):
    monkeypatch.setattr(db, "get_settings", lambda: _postgres_settings(app_user="configured_app"))
    monkeypatch.setattr(db, "postgres_engine", lambda: FakeEngine(FakeConnection()))
    assert db.postgres_health() == {"status": "unavailable", "pgvector": "ready", "role": "misconfigured"}


def test_postgres_health_does_not_expose_credentials_when_not_configured(monkeypatch):
    monkeypatch.setattr(db, "get_settings", lambda: _postgres_settings(url="", app_user=""))
    assert db.postgres_health() == {"status": "not_configured", "pgvector": "unverified", "role": "unverified"}


@pytest.mark.skipif(os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="run inside the API container against configured PostgreSQL")
def test_live_postgres_authentication_pgvector_and_session_crud_from_api_container(monkeypatch):
    monkeypatch.setenv("DATABASE_BACKEND", "postgresql")
    get_settings.cache_clear()
    db.reset_engines()
    assert db.postgres_health() == {"status": "ready", "pgvector": "ready", "role": "restricted"}
    user_id = "db-probe-" + uuid.uuid4().hex
    research_id = "db-probe-" + uuid.uuid4().hex
    db.init_db()  # Creates an empty PostgreSQL schema if needed; no SQLite rows are copied.
    try:
        db.create_user(user_id, "Connectivity probe", user_id + "@example.invalid", "not-a-real-login-hash")
        db.create_session(research_id, "PostgreSQL smoke test", "brief", user_id)
        db.update_session(research_id, status="completed", stage="completed", payload={"probe": True})
        saved = db.get_session(research_id, user_id)
        assert saved["payload"] == {"probe": True}
        assert [row["event"] for row in saved["events"]] == ["queued", "completed"]
        assert any(row["research_id"] == research_id for row in db.list_sessions(user_id=user_id))
    finally:
        from sqlalchemy import text

        with db.connection() as connection:
            connection.execute(text("DELETE FROM research_events WHERE research_id=:research_id"),
                               {"research_id": research_id})
            connection.execute(text("DELETE FROM research_sessions WHERE research_id=:research_id"),
                               {"research_id": research_id})
            connection.execute(text("DELETE FROM users WHERE user_id=:user_id"), {"user_id": user_id})
        db.reset_engines()
        get_settings.cache_clear()
