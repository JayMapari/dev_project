"""Offline tests and a repeatable timing comparison for the research stage."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event, Lock, get_ident
from time import sleep

import pytest
import requests
import tavily
from fastapi.testclient import TestClient
from tavily.errors import BadRequestError, InvalidAPIKeyError, UsageLimitExceededError
from tavily.errors import TimeoutError as TavilyTimeout

from api.main import create_app
from config.settings import get_settings
from database import db
from orchestration.graph import build_graph
from orchestration.state import initial_state
from tools import search


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("CONTENT_EXTRACTION_ENABLED", "false")
    monkeypatch.setenv("TAVILY_API_KEY", "dummy-tavily")
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-gemini")
    monkeypatch.delenv("MAX_PARALLEL_RESEARCH_TASKS", raising=False)
    monkeypatch.delenv("PARALLEL_RESEARCH_ENABLED", raising=False)
    get_settings.cache_clear()
    monkeypatch.setattr(search, "sleep", lambda _: None)
    monkeypatch.setattr(requests.Session, "request", lambda *a, **k: pytest.fail("unexpected HTTP"))
    yield
    get_settings.cache_clear()


def configure(monkeypatch, enabled, limit):
    monkeypatch.setenv("PARALLEL_RESEARCH_ENABLED", str(enabled).lower())
    monkeypatch.setenv("MAX_PARALLEL_RESEARCH_TASKS", str(limit))
    get_settings.cache_clear()


def fake_agents(tasks, analysis):
    return {
        "planner": lambda topic, depth: {"subtopics": tasks},
        "analysis": analysis,
        "fact_check": lambda *args: [],
        "writer": lambda *args: {"executive_summary": "Offline"},
        "reviewer": lambda *args: {"needs_revision": False},
    }


def response(query):
    return {"results": [{"url": f"https://example.org/{query}", "title": query, "content": "Evidence"}]}


def test_parallel_vs_sequential(monkeypatch):
    assert get_settings().research_concurrency == 3
    tasks = [f"q{i}" for i in range(6)]
    lock = Lock()

    def run(enabled, limit):
        configure(monkeypatch, enabled, limit)
        peak = active = 0
        done, analyzed = [], []

        def fake_search(self, query, **kwargs):
            nonlocal peak, active
            with lock:
                active += 1
                peak = max(peak, active)
            sleep(0.1)
            with lock:
                active -= 1
                done.append(query)
            return response(query)

        def analyze(topic, findings):
            assert active == 0 and sorted(done) == tasks
            analyzed.append(findings)
            return {}

        monkeypatch.setattr(tavily.TavilyClient, "search", fake_search)
        graph = build_graph(fake_agents(tasks, analyze))
        state = graph.invoke(initial_state("test", "Topic"))
        assert len(analyzed) == 1
        assert [f["title"] for f in analyzed[0]] == tasks
        assert peak == (limit if enabled else 1)
        assert all(p["status"] == "completed" for p in state["task_progress"].values())
        print(f"enabled={enabled}, peak={peak}, research={state['research_duration_ms']}ms")
        return state["research_duration_ms"]

    sequential = run(False, 3)
    parallel = run(True, 3)
    run(True, 2)
    assert parallel < sequential


def test_sessions_share_worker_budget(monkeypatch):
    configure(monkeypatch, True, 2)
    barrier = Barrier(2, timeout=5)
    lock = Lock()
    active = peak = 0

    def fake_search(self, query, **kwargs):
        nonlocal peak, active
        with lock:
            active += 1
            peak = max(peak, active)
        sleep(0.05)
        with lock:
            active -= 1
        return response(query)

    def run(name):
        graph = build_graph(fake_agents([name + str(i) for i in range(4)], lambda *args: {}))
        barrier.wait()
        result = graph.invoke(initial_state(name, "Topic"))
        assert len(result["task_progress"]) == 4
        assert all(q.startswith(name) for q in result["task_progress"])

    monkeypatch.setattr(tavily.TavilyClient, "search", fake_search)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(run, ["a", "b"]))
    assert peak == 2


def test_deduplication_and_partial_failure(monkeypatch):
    calls = Counter()
    lock = Lock()

    def fake_search(self, query, **kwargs):
        with lock:
            calls[query] += 1
        if query == "broken":
            raise BadRequestError("private-key-detail")
        if query == "First task":
            sleep(0.03)  # Finish last, but keep planner order for attribution.
            return {"results": [{"url": "https://example.org/a/", "score": 0.9, "content": "First",
                                 "publishedDate": "2026-01-01", "metadata": {"issuer": "A"}}]}
        return {"results": [{"url": "https://example.org/a", "content": "Duplicate", "score": 0.7},
                            {"url": "https://example.org/b", "citations": ["https://example.org/a"]}]}

    monkeypatch.setattr(tavily.TavilyClient, "search", fake_search)
    tasks = ["  First  task", "broken", "second", "first TASK ", "", " second "]
    analyzed = []
    graph = build_graph(fake_agents(tasks, lambda _, sources: analyzed.append(sources) or {}))
    state = graph.invoke(initial_state("test", "Topic"))
    assert calls == {"First task": 1, "broken": 1, "second": 1}
    assert analyzed == [state["research_findings"]]
    first, second = analyzed[0]
    assert first["task"] == "First task" and first["original_url"] == "https://example.org/a/"
    assert first["published_date"] == "2026-01-01" and first["metadata"]["issuer"] == "A"
    assert first["score"] == 0.9 and first["also_found"][0]["score"] == 0.7
    assert second["citations"] == [first["url"]]
    assert state["task_progress"]["broken"]["status"] == "failed"
    assert "private-key-detail" not in str(state)
    assert state["agent_status"]["researcher"] == "partial"
    assert state["final_report"]["executive_summary"] == "Offline"


@pytest.mark.parametrize(("failure", "attempts"), [
    (TavilyTimeout(12), 2), (requests.ConnectionError(), 2),
    (UsageLimitExceededError("limit"), 1), (InvalidAPIKeyError("private"), 1),
    (BadRequestError("bad query"), 1),
])
def test_retry_budget_and_no_analysis_on_failure(monkeypatch, failure, attempts):
    timeouts = []

    def fail(self, **kwargs):
        timeouts.append(kwargs["timeout"])
        raise failure

    monkeypatch.setattr(tavily.TavilyClient, "search", fail)
    graph = build_graph(fake_agents(["one"], lambda *_: pytest.fail("no usable evidence")))
    state = graph.invoke(initial_state("test", "Topic"))
    assert timeouts == [12] * attempts
    assert state["agent_status"]["workflow"] == "failed"
    assert state["task_progress"]["one"]["status"] == "failed"
    assert state["errors"] and "private" not in str(state)


def test_transient_retry_succeeds(monkeypatch):
    calls = []

    def flaky(self, query, **kwargs):
        calls.append(query)
        if len(calls) == 1:
            resp = requests.Response()
            resp.status_code = 503
            raise requests.HTTPError(response=resp)
        return response(query)

    monkeypatch.setattr(tavily.TavilyClient, "search", flaky)
    assert search.search_web("retry")[0]["title"] == "retry"
    assert calls == ["retry", "retry"]


@pytest.mark.parametrize("parallel", [False, True])
def test_live_task_updates_serialized_by_api(monkeypatch, tmp_path, parallel):
    configure(monkeypatch, parallel, 3)
    monkeypatch.setattr(db, "_db_path", lambda: tmp_path / "session.db")
    ready, release = Event(), Event()
    writers, workers = set(), set()
    save = db.update_session

    def record(research_id, **kwargs):
        writers.add(get_ident())
        save(research_id, **kwargs)
        tasks = kwargs["payload"]["task_progress"]
        if tasks.get("one", {}).get("status") == "running" and (
            not parallel or tasks["two"]["status"] == "failed"
        ):
            ready.set()

    def wait_for_ui(self, query, **kwargs):
        workers.add(get_ident())
        if query == "one":
            assert release.wait(10)
            return response(query)
        raise BadRequestError("private")

    graph = build_graph(fake_agents(["one", "two"], lambda *args: {}))
    monkeypatch.setattr("orchestration.graph.build_graph", lambda: graph)
    monkeypatch.setattr(db, "update_session", record)
    monkeypatch.setattr(tavily.TavilyClient, "search", wait_for_ui)
    from auth_test_utils import authenticated_app
    with TestClient(authenticated_app()) as client, ThreadPoolExecutor(1) as pool:
        job = pool.submit(client.post, "/research", json={"topic": "Offline test"})
        try:
            assert ready.wait(10)
            path = "/research/" + db.list_sessions()[0]["research_id"]
            live = client.get(path).json()
            assert live["task_progress"]["one"]["status"] == "running"
            assert live["task_progress"]["two"]["status"] == ("failed" if parallel else "pending")
            assert live["research_started_at"] and live["research_duration_ms"] is None
        finally:
            release.set()
        assert job.result().status_code == 202
        final = client.get(path).json()
    assert final["status"] == "completed" and len(final["sources"]) == 1
    assert final["task_progress"]["one"]["status"] == "completed"
    assert final["task_progress"]["two"]["status"] == "failed"
    assert final["research_duration_ms"] >= 0
    assert len(writers) == 1 and not writers.intersection(workers)


@pytest.mark.parametrize("limit", ["0", "-1", "not-an-int"])
def test_invalid_limit_fails_before_search(monkeypatch, limit):
    monkeypatch.setenv("MAX_PARALLEL_RESEARCH_TASKS", limit)
    with pytest.raises(ValueError, match="MAX_PARALLEL_RESEARCH_TASKS"):
        get_settings()


def test_blank_plan_ends_without_spending_provider_calls():
    graph = build_graph(fake_agents([" ", ""], lambda *_: pytest.fail("empty plan analyzed")))
    state = graph.invoke(initial_state("test", "Topic"))
    assert state["research_tasks"] == []
    assert state["agent_status"]["workflow"] == "failed"


def test_dashboard_task_summary(monkeypatch):
    from types import SimpleNamespace
    from streamlit.testing.v1 import AppTest

    row = {"query": "Offline study", "research_id": "test", "status": "running"}
    progress = {
        "First": {"status": "completed", "duration_ms": 200, "source_count": 1},
        "Second": {"status": "failed", "duration_ms": 300, "error": "Search timed out."},
        "Third": {"status": "running"},
        "Fourth": {"status": "pending"},
    }
    details = {**row, "agent_status": {"researcher": "running"}, "task_progress": progress,
               "stage": "research_one", "research_duration_ms": None}
    endpoints = {"readiness": {"missing_keys": []}, "history": [row], "test": details}

    def get(url, **kwargs):
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: endpoints[url.split("/")[-1]])

    monkeypatch.setattr(requests, "get", get)
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "frontend" / "app.py")).run(timeout=10)
    assert not app.exception
    assert any("1 completed" in c.value and "1 failed" in c.value for c in app.caption)
    assert len(app.text) == 4
    assert "Running" in app.text[2].value and "Pending" in app.text[3].value
    progress["Third"] = progress["Fourth"] = {"status": "completed", "duration_ms": 100}
    details.update(research_duration_ms=750, agent_status={"analysis": "running"},
                   sources=[{"url": "https://example.org"}])
    app.run(timeout=10)
    assert not app.exception
    assert any("3 completed" in c.value and "0.75 seconds" in c.value for c in app.caption)
    assert any("Some searches failed" in w.value for w in app.warning)
