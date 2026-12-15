"""API validation and error response tests."""
import pytest
from fastapi.testclient import TestClient

from api.main import create_app


def test_research_request_validates_topic_before_creating_job(monkeypatch):
    from database import db
    monkeypatch.setattr(db, "create_session", lambda *args: pytest.fail("invalid input must not create a row"))
    with TestClient(create_app()) as client:
        response = client.post("/research", json={"topic": "x"})
    assert response.status_code == 422


def test_unknown_session_returns_404(monkeypatch):
    from database import db
    monkeypatch.setattr(db, "get_session", lambda research_id: None)
    with TestClient(create_app()) as client:
        response = client.get("/research/unknown")
    assert response.status_code == 404
