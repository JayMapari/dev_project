"""Tavily search adapter."""
from __future__ import annotations

from config.settings import get_settings


def normalize_results(response: dict) -> list[dict]:
    """Normalize Tavily records and discard malformed or duplicate URLs."""
    normalized = []
    seen: set[str] = set()
    for row in response.get("results", []):
        url = str(row.get("url", "")).strip()
        if not url or url in seen:
            continue
        seen.add(url)
        normalized.append({
            "title": row.get("title") or "Untitled source",
            "url": url,
            "content": row.get("content") or "",
            "published_date": row.get("published_date") or row.get("publishedDate"),
            "score": row.get("score"),
        })
    return normalized


def search_web(query: str, max_results: int = 5) -> list[dict]:
    """Search Tavily, raising a clear runtime error for missing keys/provider errors."""
    key = get_settings().tavily_api_key
    if not key:
        raise RuntimeError("TAVILY_API_KEY is required for web research")
    try:
        from tavily import TavilyClient

        response = TavilyClient(api_key=key).search(
            query=query, max_results=max(1, min(max_results, 10)), include_answer=False
        )
    except Exception as exc:
        raise RuntimeError(f"Tavily search failed: {exc}") from exc
    return normalize_results(response)
