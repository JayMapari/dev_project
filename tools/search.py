"""Tavily search adapter."""
from __future__ import annotations

from time import sleep

import requests

from config.settings import get_settings

SEARCH_TIMEOUT_SECONDS = 12
MAX_ATTEMPTS = 2


class TavilyAuthenticationError(RuntimeError):
    """Tavily rejected the configured search key."""


class TavilyLimitError(RuntimeError):
    """Tavily rejected the request due to account or rate limits."""


def normalize_results(response: dict) -> list[dict]:
    """Return one record per URL, retaining alternate snippets and attribution."""
    normalized = {}
    for row in response.get("results", []):
        if not isinstance(row, dict) or not isinstance(row.get("url"), str):
            continue
        url = row["url"].strip()
        if not url:
            continue
        record = {
            **{k: row[k] for k in (
                "metadata", "citations", "source_urls", "favicon", "author", "authors", "publisher",
                "evidence", "methodology", "peer_reviewed", "doi", "source_type", "publication_date",
                "sponsored", "disclosure", "canonical_url", "syndicated_from", "accessible",
                "content_available", "funding", "methods", "issuer", "byline", "organization",
                "type", "relevance_score", "datePublished",
                "raw_content", "description", "site_name", "paywalled", "isAccessibleForFree",
            ) if k in row},
            "title": row.get("title") or "Untitled source",
            "url": url,
            "content": row.get("content") or "",
            "published_date": row.get("published_date") or row.get("publishedDate"),
            "score": row.get("score"),
        }
        if url in normalized:
            normalized[url].setdefault("also_found", []).append(record)
        else:
            normalized[url] = record
    return list(normalized.values())


def search_web(query: str, max_results: int = 5) -> list[dict]:
    """Search Tavily, raising a clear runtime error for missing keys/provider errors."""
    settings = get_settings()
    key = settings.tavily_api_key
    if not key.strip():
        raise RuntimeError("TAVILY_API_KEY is required for web research")
    from tavily import TavilyClient

    with TavilyClient(api_key=key) as client:
        return _search_with_retries(client, query, max_results, raw=getattr(settings, "content_extraction_enabled", True))


def _search_with_retries(client, query: str, max_results: int, *, raw: bool = True) -> list[dict]:
    """Retry only transport failures and transient server responses."""
    from tavily.errors import InvalidAPIKeyError, UsageLimitExceededError
    from tavily.errors import TimeoutError as TavilyTimeout

    for attempt in range(MAX_ATTEMPTS):
        try:
            extra = {}
            if raw:
                extra = {"include_raw_content": "text", "include_published_date": True}
            response = client.search(
                query=query, max_results=max(1, min(max_results, 10)),
                include_answer=False, timeout=SEARCH_TIMEOUT_SECONDS, **extra,
            )
            return normalize_results(response)
        except InvalidAPIKeyError:
            raise TavilyAuthenticationError() from None
        except UsageLimitExceededError:
            raise TavilyLimitError() from None
        except (TavilyTimeout, TimeoutError, requests.Timeout):
            if attempt + 1 == MAX_ATTEMPTS:
                raise TimeoutError("Tavily search timed out") from None
        except requests.HTTPError as exc:
            if exc.response is None or exc.response.status_code not in {500, 502, 503, 504}:
                raise RuntimeError("Tavily search failed") from None
        except requests.ConnectionError:
            pass
        except Exception:
            raise RuntimeError("Tavily search failed") from None
        if attempt + 1 < MAX_ATTEMPTS:
            sleep(0.5)
    raise RuntimeError("Tavily search unavailable")
