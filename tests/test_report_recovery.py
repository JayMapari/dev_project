"""Report generation, bounded inputs and late-stage recovery with no live calls."""
import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import langchain_google_genai
import pytest
import requests
from fastapi.testclient import TestClient
from langchain_google_genai.chat_models import GoogleRateLimitError

from agents import common
from agents.reviewer import Review
from agents.writer import Report
from api.main import create_app
from config.settings import get_settings
from database import db
from orchestration.state import initial_state


@pytest.fixture
def offline(monkeypatch, tmp_path):
    monkeypatch.setenv("GEMINI_API_KEY", "dummy")
    monkeypatch.setenv("TAVILY_API_KEY", "")
    monkeypatch.setattr(db, "_db_path", lambda: tmp_path / "recovery.db")
    get_settings.cache_clear()
    calls = []
    responses = []

    class Model:
        def __init__(self, **kwargs):
            pass

        def with_structured_output(self, schema):
            self.schema = schema
            return self

        def invoke(self, prompt):
            calls.append((self.schema, prompt))
            assert responses, "Unexpected model call"
            response = responses.pop(0)
            if isinstance(response, Exception):
                raise response
            return response

    monkeypatch.setattr(langchain_google_genai, "ChatGoogleGenerativeAI", Model)
    yield calls, responses
    get_settings.cache_clear()


URL = "https://example.org/0"
REPORT = {"executive_summary": "Finding", "conclusion": "Summary",
          "sections": [{"title": "Study", "content": "Finding"}],
          "references": [{"title": "Paper", "url": URL}]}


def seed(stage):
    state = initial_state("saved", "Solar energy")
    state["agent_status"] = {"fact_checker": "completed", stage: "failed", "workflow": "failed"}
    state["research_findings"] = [{"url": URL, "content": "Evidence", "metadata": {"author": None}},
                                  {"url": "https://example.org/b", "content": "Unrelated content"}]
    state["verified_claims"] = [{"claim": "Finding", "source_urls": [URL], "status": "verified"}]
    state["errors"] = ["Research workflow failed (RuntimeError)"]
    if stage == "reviewer":
        state["agent_status"]["writer"] = "completed"
        state["final_report"] = deepcopy(REPORT)
    db.create_session("saved", "Solar energy", "brief")
    db.update_session("saved", status="failed", stage="failed", payload=state)
    return state


def test_budget_is_json_safe_and_keeps_cited_sources():
    rows = [{"url": f"https://example.org/{i}", "content": 'A\n"Ω' * 3000, "title": str(i)}
            for i in range(35)]
    snapshot = deepcopy(rows)
    for cited, budget in ((None, 40_000), ({URL}, 16_000), (set(), 16_000)):
        prompt, known = common.evidence_context(rows, cited=cited)
        assert len(prompt) <= budget
        groups = json.loads(prompt.split("\n", 1)[1])
        assert known == {row["url"] for group in groups.values() for row in group}
        assert known == (cited or {r["url"] for r in rows})
    assert rows == snapshot


@pytest.mark.parametrize("stage", ["writer", "reviewer"])
def test_retries_only_failed_tail(offline, stage):
    calls, responses = offline
    with TestClient(create_app()) as client:
        state = seed(stage)
        if stage == "writer":
            responses.append(REPORT)
        responses.append({"needs_revision": False})
        assert client.get("/research/saved").json()["retry_stage"] == stage
        assert client.post("/research/saved/retry").status_code == 202
        result = client.get("/research/saved").json()
        assert result["status"] == "completed" and result["errors"] == []
        assert result["sources"] == state["research_findings"]
        assert client.get("/research/saved/report").json() == REPORT
        assert client.post("/research/saved/retry").status_code == 409
        assert [schema for schema, _ in calls] == ([Report, Review] if stage == "writer" else [Review])
        assert all("Unrelated content" not in prompt and URL in prompt for _, prompt in calls)


def test_failed_retry_keeps_draft_and_safe_error(offline):
    calls, responses = offline
    with TestClient(create_app()) as client:
        seed("reviewer")
        responses.append(GoogleRateLimitError("secret detail"))
        assert client.post("/research/saved/retry").status_code == 202
        result = client.get("/research/saved").json()
        assert result["status"] == "failed" and result["retry_stage"] == "reviewer"
        assert "429" in result["errors"][0] and "Reviewer" in result["errors"][0]
        assert "secret detail" not in str(result) and len(calls) == 1
        assert db.get_session("saved")["payload"]["final_report"] == REPORT


def test_invalid_model_response_retry_is_bounded(offline):
    calls, responses = offline
    responses.extend([None, REPORT])
    assert common.invoke_json("Prompt", Report).model_dump() == REPORT
    responses.extend([{}, {}])
    with pytest.raises(common.GeminiGenerationError, match="invalid structured"):
        common.invoke_json("Prompt", Report)
    assert len(calls) == 4


def test_retry_excludes_early_failures_and_duplicate_claims(offline):
    with TestClient(create_app()) as client:
        seed("analysis")
        assert client.post("/research/saved/retry").status_code == 409
        assert client.post("/research/missing/retry").status_code == 404
        stamp = db.get_session("saved")["updated_at"]
        assert db.queue_report_retry("saved", stamp, "writer")
        assert not db.queue_report_retry("saved", stamp, "writer")


@pytest.mark.parametrize(("stage", "label"), [
    ("writer", "Retry report writing"), ("reviewer", "Retry report review"),
])
def test_legacy_dashboard_recovery_action(offline, monkeypatch, stage, label):
    from streamlit.testing.v1 import AppTest

    with TestClient(create_app()) as client:
        seed(stage)
        row = client.get("/research/saved").json()
    endpoints = {"readiness": {"missing_keys": []}, "history": [row], "saved": row}
    def get(url, **kwargs):
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: endpoints[url.split("/")[-1]])
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(requests, "post", lambda *a, **k: pytest.fail("Retry must require a click"))
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "frontend" / "app.py")).run(timeout=12)
    assert not app.exception and "RuntimeError" not in app.error[0].value
    assert label in [button.label for button in app.button]
