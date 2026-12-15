"""Citation checker tests."""
from tools.citation_checker import check_citations


def test_citation_checker_marks_missing_and_unknown_sources():
    claims = [
        {"claim": "supported", "source_urls": ["https://known.example"]},
        {"claim": "missing", "source_urls": []},
        {"claim": "unknown", "source_urls": ["https://other.example"]},
    ]
    checked = check_citations(claims, [{"url": "https://known.example"}])
    assert checked[0]["citation_valid"] is True
    assert checked[1]["citation_valid"] is False
    assert checked[2]["source_urls"] == []
