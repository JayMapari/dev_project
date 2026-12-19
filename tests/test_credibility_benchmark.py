"""Fixed synthetic retrieval order and independently assigned topical judgments."""
from collections import Counter
from math import log2
from statistics import mean, median
from time import perf_counter

import pytest

from agents import credibility
from agents.researcher import research_task
from config.settings import get_settings
from orchestration.graph import build_graph
from orchestration.state import initial_state
from tools.search import normalize_results

# 0 unrelated, 1 tangential, 2 directly relevant, 3 directly answers the question.
# Keep grades external to provider responses and model inputs.
CASES = {
    "Solar storage costs": [
        (0, "Weather report", "Northern rainfall statistics", {}),
        (1, "Solar installations", "Buy now for rooftop installation.", {}),
        (3, "Solar storage costs", "Survey of 800 installations with dataset and cost breakdown.",
         {"publisher": "Energy Lab", "published_date": "2025", "author": "Pat", "peer_reviewed": True}),
        (2, "Solar storage", "Our costs did not decrease after several years.", {"author": "Sam"}),
        (0, "Water systems", "Reservoir capacity survey.", {"publisher": "City Office"}),
    ],
    "Python async cancellation": [
        (2, "Async cancellation", "Python tasks can be interrupted.", {"source_type": "forum"}),
        (0, "Weather bulletin", "Storm arrival times", {"source_type": "government report"}),
        (1, "Python basics", "Working with lists.", {}),
        (3, "Python async cancellation guide", "Cancel a task and handle the cancellation exception.",
         {"source_type": "Official technical documentation", "publisher": "Project", "published_date": "2026"}),
        (2, "Async cleanup", "Python cancellation can delay cleanup.", {"author": "Lee"}),
    ],
    "Foundations of graph theory": [
        (0, "Dashboard design", "Drawing a pie chart.", {}),
        (3, "Foundations of graph theory", "Early proofs of graph traversal with references.",
         {"author": "Kim", "published_date": "1950", "peer_reviewed": True, "methodology": "Formal proof"}),
        (1, "Graph tools", "Free trial of network visualization software.", {}),
        (0, "Economic outlook", "Market forecast for industrial production.", {"publisher": "Analytics"}),
        (2, "Graph theory", "Historical development of graph algorithms.", {"publisher": "Archive"}),
    ],
}


def metrics(grades):
    def dcg(values):
        return sum((2**g - 1) / log2(i + 2) for i, g in enumerate(values[:3]))
    return sum(g >= 2 for g in grades[:3]) / 3, dcg(grades) / dcg(sorted(grades, reverse=True))


def test_fixed_ranking_benchmark(monkeypatch):
    monkeypatch.setenv("CONTENT_EXTRACTION_ENABLED", "false")
    monkeypatch.setenv("SOURCE_CREDIBILITY_LLM_ENABLED", "false")
    monkeypatch.setenv("SOURCE_CREDIBILITY_WEIGHTS", "25,25,25,15,10")
    monkeypatch.setenv("SOURCE_CREDIBILITY_MIN_SCORE", "60")
    monkeypatch.setattr(credibility, "invoke_json", lambda *a, **kw: pytest.fail("Unexpected model call"))
    counts, scores = {}, {}
    cold, warm = [], []
    try:
        for enabled in (False, True):
            monkeypatch.setenv("SOURCE_CREDIBILITY_ENABLED", str(enabled))
            get_settings.cache_clear()
            calls = counts[enabled] = Counter()
            quality = []
            def mock_search(query):
                calls["search"] += 1
                return normalize_results({"results": [
                    {"title": title, "content": content, "url": f"https://fixture.test/{i}", **meta}
                    for i, (_, title, content, meta) in enumerate(CASES[query])
                ]})
            def model(value):
                calls["model"] += 1
                return value
            graph = build_graph({
                "planner": lambda topic, depth: model({"subtopics": [topic]}),
                "research": lambda q: research_task(q, mock_search),
                "analysis": lambda topic, rows: model({"order": [r["url"] for r in rows]}),
                "fact_check": lambda *args: model([]), "writer": lambda *args: model({}),
                "reviewer": lambda *args: model({}),
            })
            for topic, labels in CASES.items():
                state = graph.invoke(initial_state("benchmark", topic))
                assert state["agent_status"]["credibility"] == ("completed" if enabled else "disabled")
                order = [int(url.split("/")[-1]) for url in state["analysis"]["order"]]
                assert sorted(order) == list(range(len(labels)))
                quality.append(metrics([labels[i][0] for i in order]))
                if enabled:
                    assert state["source_credibility"]["llm_calls"] == 0
                    records = state["search_results"][0]["findings"]
                    for _ in range(30):
                        credibility._cache.clear()
                        for timings in (cold, warm):
                            start = perf_counter()
                            credibility.evaluate_sources(topic, records, get_settings())
                            timings.append(1000 * (perf_counter() - start))
            scores[enabled] = [mean(metric) for metric in zip(*quality)]
            print(f"enabled={enabled} P@3={scores[enabled][0]:.3f} nDCG@3={scores[enabled][1]:.3f} {calls}")
        print(f"Evaluation only per five sources, median cold={median(cold):.3f}ms warm={median(warm):.3f}ms")
        # A claim-free report skips the Fact Checker call: planner, analysis,
        # writer and reviewer each make one structured model call per query.
        assert counts[True] == counts[False] == {"search": 3, "model": 12}
        assert all(new > old for new, old in zip(scores[True], scores[False]))
    finally:
        get_settings.cache_clear()
        credibility._cache.clear()
