"""Bounded, best-effort enrichment of merged Tavily sources before scoring."""
from __future__ import annotations

import re
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, wait
from functools import lru_cache
from hashlib import sha256
from threading import Lock
from time import monotonic
from urllib.parse import urljoin

import trafilatura
from lxml import html as lxml_html

from config.settings import Settings
from tools import scraper
from tools.credibility import INJECTION
from tools.scraper import FetchError, MAX_BYTES, remaining, validate_url
from tools.source_metadata import canonical, extract, published, text

# Match the existing evidence window. The original provider records stay in search_results.
CONTENT_LIMIT = 12_000
MIN_CONTENT = 600
FIELDS = {"title": "title", "author": "author", "published_date": "publication_date",
          "publisher": "publisher", "description": "description", "canonical_url": "canonical_url"}
RESTRICTED = re.compile(
    r"""["']?isAccessibleForFree["']?\s*:\s*["']?false\b|"""
    r"\b(?:subscribe|sign in|log in|register) to (?:continue|read|unlock)|"
    r"\b(?:subscribers? only|subscription required|access denied|verify you are human)\b", re.I)
_cache = OrderedDict()
_cache_lock = Lock()


@lru_cache(maxsize=512)
def _page_lock(key: bytes):
    return Lock()


def _check_content(body: str):
    if RESTRICTED.search(body):
        raise FetchError("Access restricted")
    if INJECTION.search(body):
        raise FetchError("Instruction-like content")


def extract_html(html: str | bytes, url: str) -> dict:
    """Extract article fields offline from supplied HTML. Never follow document links."""
    if not html or len(html) > MAX_BYTES or (isinstance(html, str) and len(html.encode()) > MAX_BYTES):
        raise FetchError("Empty or oversized HTML")
    validate_url(url)
    try:
        parser = lxml_html.HTMLParser(no_network=True, recover=True, huge_tree=False)
        tree = lxml_html.fromstring(html, parser=parser)
        for tag in tree.iter("meta"):
            if (tag.get("name", "").casefold() in ("robots", "researchassistant") and
                    re.search(r"\b(none|noindex|nosnippet|noai)\b", tag.get("content", ""), re.I)):
                raise FetchError("Page restricts reuse")
        for tag in tree.iter("script"):
            if tag.get("type", "").lower() == "application/ld+json" and RESTRICTED.search(tag.text or ""):
                raise FetchError("Access restricted")
        if tree.xpath('//input[@type="password"] | //*[@itemprop="isAccessibleForFree" and @content="false"]'):
            raise FetchError("Login required")
        visible = " ".join(tree.xpath("//body//text()[not(ancestor::script or ancestor::style)]"))
        if RESTRICTED.search(visible):
            raise FetchError("Access restricted")
        canonical = None
        for link in tree.iter("link"):
            href = link.get("href")
            if href and "canonical" in link.get("rel", "").lower().split():
                try:
                    canonical = validate_url(urljoin(url, href)).geturl()
                except (FetchError, ValueError):
                    pass
                break
        doc = trafilatura.bare_extraction(
            tree, with_metadata=True, include_comments=False, include_images=False,
            include_links=False, fast=True, date_extraction_params={"original_date": True, "extensive_search": False},
        )
        if doc is None or not text(doc.text):
            raise FetchError("No article content")
        site = text(doc.sitename)
        # Trafilatura may synthesize a site label from a URL when attribution is absent.
        if site and doc.hostname and site.casefold() in (doc.hostname.casefold(), "www." + doc.hostname.casefold()):
            site = None
        fields = {"title": text(doc.title), "author": text(doc.author), "published_date": published(doc.date),
                  "site_name": site, "description": text(doc.description), "canonical_url": canonical,
                  "content": text(doc.text)}
        for value in fields.values():
            if value:
                _check_content(value)
        return fields
    except FetchError:
        raise
    except Exception:
        raise FetchError("HTML extraction failed") from None


@lru_cache(maxsize=4)
def _workers(limit: int):
    # A process-wide pool also bounds concurrent sessions and slow outstanding DNS calls.
    return ThreadPoolExecutor(max_workers=limit, thread_name_prefix="page-extract")


def _load(key: bytes, url: str, raw: str, deadline: float):
    remaining(deadline)
    with _cache_lock:
        entry = _cache.get(key)
        if entry and monotonic() < entry[0]:
            _cache.move_to_end(key)
            return entry[1], entry[2], True

    cacheable = True
    if raw:
        if re.search(r"<(?:!doctype html|html|head|article|body|p)\b", raw[:2048], re.I):
            fields, method = extract_html(raw, url), "tavily_html"
        else:
            _check_content(raw)
            fields, method = {"content": raw[:CONTENT_LIMIT]}, "tavily_text"
    else:
        html, final, cacheable = scraper.fetch_html(url, deadline)
        remaining(deadline)
        fields, method = extract_html(html, final), "trafilatura"
    remaining(deadline)
    if cacheable:
        with _cache_lock:
            _cache[key] = monotonic() + 900, fields, method
            if len(_cache) > 256:
                _cache.popitem(last=False)
    return fields, method, False


def _raw(source: dict) -> str:
    return max((row["raw_content"].strip() for row in [source, *source.get("also_found", [])]
                if isinstance(row.get("raw_content"), str)), key=len, default="")


def _enrich(source: dict, deadline: float, timeout: float):
    deadline = min(deadline, monotonic() + timeout)
    for row in [source, *source.get("also_found", [])]:
        if RESTRICTED.search(text(row.get("content")) or ""):
            raise FetchError("Access restricted")
        for item in (row, row.get("metadata")):
            if isinstance(item, dict) and (item.get("accessible") is False or item.get("paywalled") is True or
                                           str(item.get("isAccessibleForFree")).lower() == "false"):
                raise FetchError("Access restricted")
    url = validate_url(source.get("original_url") or source.get("url")).geturl()
    raw = _raw(source)
    if len(raw) > MAX_BYTES or len(raw.encode()) > MAX_BYTES:
        raise FetchError("Oversized source content")
    key = sha256((url + "\0" + raw).encode()).digest()
    # A second session requesting the same article waits for the first cache fill.
    with _cache_lock:
        lock = _page_lock(key)
    if not lock.acquire(timeout=remaining(deadline)):
        raise FetchError("Page timeout")
    try:
        fields, method, hit = _load(key, url, raw, deadline)
    finally:
        lock.release()
    result = source.copy()
    existing = extract(source)
    recovered = []
    for target, name in FIELDS.items():
        value = fields.get("site_name" if target == "publisher" else target)
        if value and not existing.get(name):
            result[target] = value
            recovered.append(target)
    body = fields["content"]
    if len(body) > len(text(source.get("content")) or ""):
        result["tavily_content"] = source.get("content")
        result["content"] = body
    result["extraction"] = {"status": "success", "method": method, "cache_hit": hit,
                            "metadata_recovered": recovered,
                            "fields": {k: v for k, v in fields.items() if k != "content" and v}}
    return result


def _select(sources: list[dict], limit: int) -> list[int]:
    candidates = {}
    for i, source in enumerate(sources):
        priority = _priority(source)
        if not priority[0]:
            continue
        # Tracking parameters and fragments should not spend a second page slot.
        # Keep origins separate even when the credibility engine groups them.
        url = source.get("url")
        try:
            parts = validate_url(url)
            key = (parts.scheme, parts.netloc.lower(), canonical(url))
        except FetchError:
            key = i
        entry = (bool(_raw(source)), priority, -i)
        if key not in candidates or entry > candidates[key]:
            candidates[key] = entry
    ordered = sorted(candidates.values(), key=lambda entry: entry[1:], reverse=True)
    return [-index for _, _, index in ordered[:limit]]


def _priority(source: dict):
    meta = extract(source)
    missing = sum(not meta[name] for name in ("title", "publisher", "author", "publication_date"))
    short = len(text(source.get("content")) or "") < MIN_CONTENT
    return (4 * int(short) + missing, meta["search_relevance"] or 0)


def enrich_sources(sources: list[dict], settings: Settings) -> tuple[list[dict], dict]:
    """Return a new ordered list. Late workers never mutate graph state or write to storage."""
    start = monotonic()
    deadline = start + settings.extraction_budget_seconds
    output = list(sources)
    selected = _select(sources, settings.extraction_max_pages)
    with _cache_lock:
        executor = _workers(settings.extraction_max_concurrency)
    pending = {executor.submit(_enrich, sources[i], deadline, settings.extraction_timeout_seconds): i
               for i in selected}
    done, late = wait(pending, timeout=max(0, deadline - monotonic()))
    stats = {"attempted": len(selected), "successful": 0, "failed": 0, "metadata_recovered": 0,
             "cache_hits": 0, "tavily_reused": 0, "skipped": len(sources) - len(selected)}
    for future in late:
        future.cancel()
    for future, i in pending.items():
        try:
            if future not in done:
                raise FetchError("Session extraction budget exhausted")
            output[i] = future.result()
        except Exception as exc:
            reason = str(exc) if isinstance(exc, FetchError) else "Extraction failed"
            output[i] = {**sources[i], "extraction": {"status": "failed", "reason": reason}}
            stats["failed"] += 1
        else:
            details = output[i]["extraction"]
            stats["successful"] += 1
            stats["cache_hits"] += int(details["cache_hit"])
            stats["metadata_recovered"] += len(details["metadata_recovered"])
            stats["tavily_reused"] += int(details["method"].startswith("tavily"))
    stats["duration_ms"] = round(1000 * (monotonic() - start), 2)
    return output, stats
