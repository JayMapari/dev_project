"""Graph integration tests with all model and search calls mocked."""
import pytest

langgraph = pytest.importorskip("langgraph")

from orchestration.graph import build_graph
from orchestration.state import initial_state
from config.settings import get_settings


@pytest.fixture(autouse=True)
def offline_graph(monkeypatch):
    # Graph fixtures have synthetic URLs. Keep their network boundary offline.
    monkeypatch.setenv("CONTENT_EXTRACTION_ENABLED", "false")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_graph_runs_complete_research_and_merges_sources():
    calls = {"reviews": 0}

    def planner(topic, depth):
        return {"topic": topic, "subtopics": ["Background", "Applications"], "research_depth": depth}

    def research(task):
        return {"task": task, "findings": [{"task": task, "url": f"https://example.org/{task.lower()}", "title": task}]}

    def analysis(topic, findings):
        return {"summary": "Mock analysis", "key_points": ["A supported point"]}

    def fact_check(result, findings):
        return [{"claim": "A supported point", "status": "verified", "source_urls": [findings[0]["url"]]}]

    def writer(topic, analysis, claims, findings, feedback=""):
        return {"executive_summary": "Mock report", "sections": [], "conclusion": "Done", "references": [{"url": f["url"], "title": f["title"]} for f in findings]}

    def reviewer(topic, report, findings):
        calls["reviews"] += 1
        return {"needs_revision": False, "feedback": []}

    result = build_graph({"planner": planner, "research": research, "analysis": analysis,
                          "fact_check": fact_check, "writer": writer, "reviewer": reviewer}).invoke(
        initial_state("test", "Agentic AI")
    )
    assert result["final_report"]["executive_summary"] == "Mock report"
    assert len(result["research_findings"]) == 2
    assert calls["reviews"] == 1


def test_revision_loop_is_bounded_to_two_attempts():
    reviews = {"count": 0}
    def reviewer(topic, report, findings):
        reviews["count"] += 1
        return {"needs_revision": True, "feedback": ["Add detail"]}
    graph = build_graph({
        "planner": lambda topic, depth: {"topic": topic, "subtopics": ["One"], "research_depth": depth},
        "research": lambda task: {"task": task, "findings": [{"url": "https://example.org", "title": "Source"}]},
        "analysis": lambda topic, findings: {"summary": "Summary", "key_points": []},
        "fact_check": lambda analysis, findings: [],
        "writer": lambda *args: {"executive_summary": "Report", "sections": [], "conclusion": "Done", "references": []},
        "reviewer": reviewer,
    })
    result = graph.invoke(initial_state("test", "Topic"))
    assert reviews["count"] == 3  # Initial report plus two allowed rewrites.
    assert result["revision_count"] == 2
