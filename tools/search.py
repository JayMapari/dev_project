"""Tavily search adapter."""
from __future__ import annotations

from config.settings import get_settings


class TavilyAuthenticationError(RuntimeError):
    """Tavily rejected the configured search key."""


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
    from tavily import TavilyClient
    from tavily.errors import InvalidAPIKeyError

    try:
        response = TavilyClient(api_key=key).search(
            query=query, max_results=max(1, min(max_results, 10)), include_answer=False
        )
    except InvalidAPIKeyError as exc:
        raise TavilyAuthenticationError() from exc
    except Exception as exc:
        raise RuntimeError("Tavily search failed") from exc
    return normalize_results(response)
