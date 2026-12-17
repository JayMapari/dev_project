"""SQLite persistence for research sessions and execution history."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote

from config.settings import get_settings


def _db_path() -> Path:
    url = get_settings().database_url
    if not url.startswith("sqlite:///"):
        raise ValueError("This MVP supports SQLite DATABASE_URL values only")
    path = Path(unquote(url.removeprefix("sqlite:///")))
    return path


def connect() -> sqlite3.Connection:
    """Open a short-lived SQLite connection with row access and busy timeout."""
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout = 10000")
    return connection


@contextmanager
def connection():
    """Yield a transaction-scoped connection and always close the handle."""
    db = connect()
    try:
        with db:
            yield db
    finally:
        db.close()


def init_db() -> None:
    """Create session and event tables idempotently."""
    with connection() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS research_sessions (
            research_id TEXT PRIMARY KEY, query TEXT NOT NULL, depth TEXT NOT NULL,
            status TEXT NOT NULL, stage TEXT NOT NULL, payload TEXT NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS research_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, research_id TEXT NOT NULL,
            event TEXT NOT NULL, created_at TEXT NOT NULL,
            FOREIGN KEY(research_id) REFERENCES research_sessions(research_id))""")


def create_session(research_id: str, query: str, depth: str) -> None:
    """Persist a queued research session."""
    now = datetime.now(timezone.utc).isoformat()
    with connection() as db:
        db.execute(
            "INSERT INTO research_sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (research_id, query, depth, "queued", "queued", "{}", now, now),
        )
        db.execute("INSERT INTO research_events(research_id,event,created_at) VALUES (?,?,?)", (research_id, "queued", now))


def update_session(research_id: str, *, status: str, stage: str, payload: dict) -> None:
    """Update session state and append a compact execution event."""
    now = datetime.now(timezone.utc).isoformat()
    safe_payload = json.dumps(payload, ensure_ascii=False, default=str)
    with connection() as db:
        db.execute(
            "UPDATE research_sessions SET status=?, stage=?, payload=?, updated_at=? WHERE research_id=?",
            (status, stage, safe_payload, now, research_id),
        )
        db.execute("INSERT INTO research_events(research_id,event,created_at) VALUES (?,?,?)", (research_id, stage, now))


def queue_report_retry(research_id: str, updated_at: str, agent: str) -> bool:
    """Claim the failed snapshot once, even if two dashboards click Retry."""
    now = datetime.now(timezone.utc).isoformat()
    with connection() as db:
        changed = db.execute(
            "UPDATE research_sessions SET status='queued',stage=?,updated_at=? "
            "WHERE research_id=? AND status='failed' AND updated_at=?",
            (agent, now, research_id, updated_at),
        )
        if not changed.rowcount:
            return False
        db.execute("INSERT INTO research_events(research_id,event,created_at) VALUES (?,?,?)",
                   (research_id, "retry_" + agent, now))
        return True


def get_session(research_id: str) -> dict | None:
    """Return a serialized session with decoded result payload."""
    with connection() as db:
        row = db.execute("SELECT * FROM research_sessions WHERE research_id=?", (research_id,)).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["payload"] = json.loads(result["payload"])
        result["events"] = [dict(item) for item in db.execute(
            "SELECT event,created_at FROM research_events WHERE research_id=? ORDER BY id", (research_id,)
        )]
        return result


def list_sessions(limit: int = 50) -> list[dict]:
    """Return newest session summaries, capped to protect API callers."""
    with connect() as db:
        rows = db.execute(
            "SELECT research_id,query,depth,status,stage,created_at,updated_at "
            "FROM research_sessions ORDER BY created_at DESC LIMIT ?", (max(1, min(limit, 100)),)
        ).fetchall()
        return [dict(row) for row in rows]
