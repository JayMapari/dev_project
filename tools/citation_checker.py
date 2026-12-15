"""Validate citation URLs and claim source references against collected records."""
from __future__ import annotations


def check_citations(claims: list[dict], sources: list[dict]) -> list[dict]:
    """Flag claims with absent or unknown URLs without asserting truth."""
    valid_urls = {source.get("url") for source in sources if source.get("url")}
    checked = []
    for claim in claims:
        urls = claim.get("source_urls", [])
        valid = [url for url in urls if url in valid_urls]
        checked.append({
            **claim,
            "source_urls": valid,
            "citation_valid": bool(urls) and len(valid) == len(urls),
            "citation_issue": None if urls and len(valid) == len(urls) else "Missing or unknown source URL",
        })
    return checked
