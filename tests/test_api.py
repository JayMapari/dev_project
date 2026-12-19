"""API validation and error response tests."""
import pytest
from fastapi.testclient import TestClient

from auth_test_utils import authenticated_app


def test_research_request_validates_topic_before_creating_job(monkeypatch):
    from database import db
    monkeypatch.setattr(db, "create_session", lambda *args: pytest.fail("invalid input must not create a row"))
    with TestClient(authenticated_app()) as client:
        response = client.post("/research", json={"topic": "x"})
    assert response.status_code == 422


def test_unknown_session_returns_404(monkeypatch):
    from database import db
    monkeypatch.setattr(db, "get_session", lambda *args: None)
    with TestClient(authenticated_app()) as client:
        response = client.get("/research/unknown")
    assert response.status_code == 404


@pytest.mark.parametrize(("gemini", "tavily", "missing"), [
    ("", " ", ["GEMINI_API_KEY", "TAVILY_API_KEY"]),
    ("", "private-tavily", ["GEMINI_API_KEY"]),
    ("private-gemini", "", ["TAVILY_API_KEY"]),
    ("private-gemini", "private-tavily", []),
])
def test_provider_readiness(monkeypatch, gemini, tavily, missing):
    from types import SimpleNamespace
    from database import db
    settings = SimpleNamespace(gemini_api_key=gemini, tavily_api_key=tavily)
    monkeypatch.setattr("api.main.get_settings", lambda: settings)
    monkeypatch.setattr(db, "create_session", lambda *args: pytest.fail("job queued without keys"))
    with TestClient(authenticated_app()) as client:
        assert client.get("/research/readiness").json() == {"missing_keys": missing}
        if missing:
            response = client.post("/research", json={"topic": "A valid topic"})
            assert response.status_code == 503
            assert all(name in response.text for name in missing)
            assert "private-" not in response.text


def test_rejected_gemini_key_has_safe_planner_error(monkeypatch, tmp_path):
    from types import SimpleNamespace
    import langchain_google_genai
    from langchain_google_genai.chat_models import GoogleAuthenticationError

    settings = SimpleNamespace(
        gemini_api_key="private-gemini", tavily_api_key="private-tavily",
        model_name="test", database_url=f"sqlite:///{tmp_path.as_posix()}/test.db",
    )
    for module in ("api.main", "agents.common", "database.db"):
        monkeypatch.setattr(f"{module}.get_settings", lambda: settings)

    def reject(**kwargs):
        raise GoogleAuthenticationError("provider detail private-gemini")

    monkeypatch.setattr(langchain_google_genai, "ChatGoogleGenerativeAI", reject)
    with TestClient(authenticated_app()) as client:
        response = client.post("/research", json={"topic": "A test topic"})
        result = client.get("/research/" + response.json()["research_id"])
    assert result.json()["status"] == "failed"
    assert result.json()["agent_status"]["planner"] == "failed"
    assert "GEMINI_API_KEY" in result.text and "401" in result.text
    assert "provider detail" not in result.text and "private-" not in result.text


@pytest.mark.parametrize(("code", "expected"), [
    (200, "accepted"), (401, "rejected"), (403, "unknown"), (429, "unknown"), (None, "unknown"),
])
def test_gemini_access_reports_only_the_outcome(monkeypatch, code, expected):
    from types import SimpleNamespace
    import httpx

    settings = SimpleNamespace(gemini_api_key="private-test", model_name="models/test")
    monkeypatch.setattr("api.main.get_settings", lambda: settings)

    async def model_lookup(self, url, *, headers):
        assert url == "https://generativelanguage.googleapis.com/v1beta/models/test"
        assert headers == {"x-goog-api-key": "private-test"}
        assert not self.follow_redirects
        if code is None:
            raise httpx.ReadTimeout("private-test")
        return httpx.Response(code, text="private-test")

    monkeypatch.setattr(httpx.AsyncClient, "get", model_lookup)
    with TestClient(authenticated_app()) as client:
        response = client.get("/research/gemini-access")
    assert response.json() == {"status": expected}


@pytest.mark.parametrize(("code", "expected"), [(200, "accepted"), (401, "rejected"), (503, "unknown")])
def test_tavily_access_hides_account_details(monkeypatch, code, expected):
    from types import SimpleNamespace
    import httpx

    monkeypatch.setattr("api.main.get_settings", lambda: SimpleNamespace(tavily_api_key="private-test"))

    async def usage_lookup(self, url, *, headers):
        assert url == "https://api.tavily.com/usage"
        assert headers == {"Authorization": "Bearer private-test"}
        assert not self.follow_redirects
        return httpx.Response(code, text="private-test")

    monkeypatch.setattr(httpx.AsyncClient, "get", usage_lookup)
    with TestClient(authenticated_app()) as client:
        response = client.get("/research/tavily-access")
    assert response.json() == {"status": expected}


def test_tavily_rejection_is_reported_at_researcher(monkeypatch, tmp_path):
    from types import SimpleNamespace
    import tavily
    from tavily.errors import InvalidAPIKeyError

    settings = SimpleNamespace(
        gemini_api_key="private-gemini", tavily_api_key="private-tavily",
        database_url=f"sqlite:///{tmp_path.as_posix()}/test.db",
    )
    for module in ("api.main", "tools.search", "database.db"):
        monkeypatch.setattr(f"{module}.get_settings", lambda: settings)
    monkeypatch.setattr("orchestration.nodes.create_plan", lambda *args: {"subtopics": ["One"]})

    def reject(*args, **kwargs):
        raise InvalidAPIKeyError("private-tavily")

    monkeypatch.setattr(tavily.TavilyClient, "search", reject)
    with TestClient(authenticated_app()) as client:
        response = client.post("/research", json={"topic": "A test topic"})
        result = client.get("/research/" + response.json()["research_id"])
    assert result.json()["status"] == "failed"
    assert result.json()["agent_status"]["researcher"] == "failed"
    assert "TAVILY_API_KEY" in result.text and "401" in result.text
    assert "private-tavily" not in result.text
