"""Research agent that searches, deduplicates, and structures source records."""
from __future__ import annotations

from tools.search import search_web


def research_task(task: str, search_fn=search_web) -> dict:
    """Search one independent task and preserve source attribution."""
    results = search_fn(task)
    findings = []
    for result in results:
        findings.append({
            "task": task,
            "title": result.get("title", "Untitled source"),
            "url": result["url"],
            "content": result.get("content", ""),
            "published_date": result.get("published_date"),
            "score": result.get("score"),
        })
    return {"task": task, "findings": findings}


def merge_findings(groups: list[dict]) -> list[dict]:
    """Merge task results once per canonical URL, preserving first occurrence."""
    seen: set[str] = set()
    merged = []
    for group in groups:
        for finding in group.get("findings", []):
            url = finding.get("url", "").strip().rstrip("/")
            if url and url not in seen:
                seen.add(url)
                merged.append({**finding, "url": url})
    return merged
