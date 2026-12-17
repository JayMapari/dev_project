"""Research agent that searches, deduplicates, and structures source records."""
from __future__ import annotations

from tools.search import search_web


def research_task(task: str, search_fn=search_web) -> dict:
    """Search one independent task and preserve source attribution."""
    results = search_fn(task)
    findings = []
    for result in results:
        findings.append({
            **result,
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
    merged = {}
    for group in groups:
        for original in group.get("findings", []):
            finding = original.copy()
            alternatives = finding.pop("also_found", [])
            url = finding.get("url", "").strip().rstrip("/")
            if not url:
                continue
            if url not in merged:
                merged[url] = {**finding, "url": url}
                if url != finding["url"]:
                    merged[url]["original_url"] = finding["url"]
            else:
                primary = merged[url]
                for key, value in finding.items():
                    if value is not None and primary.get(key) in (None, ""):
                        primary[key] = value
                # A different query may surface conflicting text on the same page.
                match = finding.copy()
                if match.get("content") == primary.get("content"):
                    match.pop("content", None)
                primary.setdefault("also_found", []).append(match)
            if alternatives:
                merged[url].setdefault("also_found", []).extend(alternatives)
    return list(merged.values())
