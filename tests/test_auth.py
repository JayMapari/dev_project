"""Account registration and sign-in."""
from fastapi.testclient import TestClient

from api.main import create_app
from database import db


def _client(tmp_path, monkeypatch):
    from types import SimpleNamespace

    settings = SimpleNamespace(
        gemini_api_key="", tavily_api_key="",
        database_url=f"sqlite:///{tmp_path.as_posix()}/auth.db",
    )
    monkeypatch.setattr("database.db.get_settings", lambda: settings)
    db.init_db()
    return TestClient(create_app())


def test_register_logs_in_and_rejects_duplicates(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as client:
        created = client.post("/auth/register", json={
            "full_name": "  Ada  Lovelace ",
            "email": "Ada@Example.com",
            "password": "secret12",
        })
        assert created.status_code == 200
        body = created.json()
        assert body["full_name"] == "Ada Lovelace"
        assert body["email"] == "ada@example.com"
        assert "password" not in body
        me = client.get("/auth/me")
        assert me.status_code == 200
        assert me.json()["email"] == "ada@example.com"
        again = client.post("/auth/register", json={
            "full_name": "Ada Lovelace",
            "email": "ada@example.com",
            "password": "secret12",
        })
        assert again.status_code == 409


def test_login_and_logout(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as client:
        client.post("/auth/register", json={
            "full_name": "Ada Lovelace", "email": "ada@example.com", "password": "secret12",
        })
        client.post("/auth/logout")
        assert client.get("/auth/me").status_code == 401
        failed = client.post("/auth/login", json={"email": "ada@example.com", "password": "wrongpass1"})
        assert failed.status_code == 401
        assert "Incorrect" in failed.json()["detail"]
        ok = client.post("/auth/login", json={"email": "ADA@example.com", "password": "secret12"})
        assert ok.status_code == 200
        assert client.get("/auth/me").json()["full_name"] == "Ada Lovelace"


def test_password_and_email_rules(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as client:
        short = client.post("/auth/register", json={
            "full_name": "Ada", "email": "ada@example.com", "password": "abc12",
        })
        assert short.status_code == 422
        letters = client.post("/auth/register", json={
            "full_name": "Ada", "email": "ada@example.com", "password": "12345678",
        })
        assert letters.status_code == 422
        email = client.post("/auth/register", json={
            "full_name": "Ada", "email": "not-an-email", "password": "secret12",
        })
        assert email.status_code == 422
