"""Unit tests for agent behavior without external API calls."""
from agents import planner, researcher


def test_planner_returns_structured_outline(monkeypatch):
    from agents.planner import ResearchPlan

    monkeypatch.setattr(planner, "invoke_json", lambda prompt, schema: schema(
        topic="placeholder", subtopics=["Architecture", "Applications"], research_depth="brief"
    ))
    result = planner.create_plan(" Agentic AI ", "brief")
    assert result == {
        "topic": "Agentic AI", "subtopics": ["Architecture", "Applications"], "research_depth": "brief"
    }


def test_research_task_normalizes_search_records():
    result = researcher.research_task("agent design", lambda query: [
        {"title": "Paper", "url": "https://example.org/paper", "content": "Evidence"}
    ])
    assert result["task"] == "agent design"
    assert result["findings"][0]["url"] == "https://example.org/paper"


def test_merge_deduplicates_urls_across_tasks():
    groups = [
        {"findings": [{"url": "https://example.org/a/", "task": "one"}]},
        {"findings": [{"url": "https://example.org/a", "task": "two"}, {"url": "https://example.org/b", "task": "two"}]},
    ]
    assert [item["url"] for item in researcher.merge_findings(groups)] == [
        "https://example.org/a", "https://example.org/b"
    ]
