"""Tests for Tavily response normalization."""
from tools.search import normalize_results


def test_normalize_results_deduplicates_and_keeps_metadata():
    result = normalize_results({"results": [
        {"title": "A", "url": "https://example.org", "published_date": "2025-01-01", "score": 0.8},
        {"title": "Duplicate", "url": "https://example.org"},
        {"title": "No URL"},
    ]})
    assert len(result) == 1
    assert result[0]["published_date"] == "2025-01-01"
    assert result[0]["score"] == 0.8
