"""Extract reported source attributes without fetching or executing web content."""
from __future__ import annotations

import math
import re
from datetime import date
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urlsplit

PEER = "Peer-reviewed research paper"
PREPRINT = "Preprint"
GOV = "Official government publication"
INSTITUTION = "University or institutional publication"
DOCS = "Official technical documentation"
INDUSTRY = "Industry research report"
NEWS = "Established news publication"
COMMERCIAL = "Commercial blog"
COMMUNITY = "Community discussion"
OPINION = "Independent commentary"
UNKNOWN = "Unknown source"
TYPES = (PEER, PREPRINT, GOV, INSTITUTION, DOCS, INDUSTRY, NEWS, COMMERCIAL, COMMUNITY, OPINION, UNKNOWN)


def domain(url) -> str | None:
    if not isinstance(url, str) or re.search(r"[\s\\\x00-\x1f]", url):
        return None
    try:
        parts = urlsplit(url)
        if (parts.scheme in ("http", "https") and parts.username is None and parts.port != 0
                and re.fullmatch(r"[\w.:-]+", parts.hostname or "")):
            return parts.hostname or None
    except ValueError:
        pass
    return None


def canonical(url) -> str | None:
    host = domain(url)
    if not host:
        return None
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if not k.lower().startswith("utm_") and k.lower() not in {"fbclid", "gclid"}]
    return parts._replace(scheme="https", netloc=parts.netloc.lower().removeprefix("www."),
                          path=parts.path.rstrip("/"), fragment="", query=urlencode(sorted(query))).geturl()


def text(value) -> str | None:
    if isinstance(value, dict):
        value = value.get("name") or value.get("url") or value.get("title")
    if isinstance(value, list):
        value = ", ".join(filter(None, (text(v) for v in value[:10] if not isinstance(v, list))))
    return (value.strip()[:12000] or None) if isinstance(value, str) else None


def published(value: str | None) -> str | None:
    if not value:
        return None
    try:
        if re.fullmatch(r"[1-9]\d{3}", value):
            return value  # Do not invent a month or day.
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        try:
            return parsedate_to_datetime(value).date().isoformat()
        except (ValueError, TypeError, OverflowError):
            return None


def extract(source: dict) -> dict:
    nested = source.get("metadata")
    nested = nested if isinstance(nested, dict) else {}

    def read(*names):
        return next((row[k] for row in (source, nested) for k in names
                     if row.get(k) not in (None, "", [], {})), None)

    def flag(name):
        value = read(name)
        return value if isinstance(value, bool) else None

    score = read("score", "relevance_score")
    if type(score) not in (int, float) or not 0 <= score <= 1 or not math.isfinite(score):
        score = None
    title = text(read("title"))
    body = text(source.get("content"))
    accessible = read("accessible", "content_available")
    return {
        "url": text(source.get("url")), "domain": domain(source.get("url")),
        "title": title if title != "Untitled source" else None,
        "author": text(read("author", "authors", "byline")),
        "publisher": text(read("publisher", "issuer", "organization", "site_name")),
        "description": text(read("description")),
        "publication_date": published(text(read("published_date", "publication_date", "publishedDate", "datePublished"))),
        "reported_source_type": text(read("source_type", "type")),
        "search_relevance": score,
        "evidence": text(read("evidence", "citations", "source_urls")),
        "methodology": text(read("methodology", "methods")),
        "doi": text(read("doi")), "peer_reviewed": flag("peer_reviewed"),
        "disclosure": text(read("disclosure", "funding")),
        "sponsored": flag("sponsored"),
        "content_available": bool(body) and accessible is not False,
        "canonical_url": text(read("canonical_url")), "syndicated_from": text(read("syndicated_from")),
    }


def classify(meta: dict, body: str) -> str:
    """Prefer publication-specific signals over generic host or genre hints."""
    host = meta["domain"] or ""
    path = urlsplit(meta["url"]).path.lower() if host else ""

    def on(*hosts):
        return any(host == h or host.endswith("." + h) for h in hosts)

    label = (meta["reported_source_type"] or "").lower().replace("_", " ")
    title = (meta["title"] or "").lower()
    publisher = (meta["publisher"] or "").lower()
    if on("arxiv.org", "biorxiv.org", "medrxiv.org") or "preprint" in label or "preprint" in title:
        return PREPRINT
    if on("reddit.com", "stackoverflow.com", "news.ycombinator.com") or label in ("forum", "community discussion") or "/forum/" in path:
        return COMMUNITY
    if meta["peer_reviewed"] or label in ("peer reviewed", "peer-reviewed", PEER.lower()):
        return PEER
    if label in ("opinion", "commentary", OPINION.lower()) or "/opinion/" in path:
        return OPINION
    if label in ("commercial blog", "company blog") or ("/blog/" in path and (publisher or meta["sponsored"])):
        return COMMERCIAL
    if label in ("industry report", INDUSTRY.lower()) or re.search(r"\b(industry report|market research report|white paper)\b", title):
        return INDUSTRY
    if label == DOCS.lower() or (on("docs.python.org", "learn.microsoft.com", "docs.aws.amazon.com",
                                       "developer.mozilla.org", "cloud.google.com", "docs.docker.com")
                                 and (path or title)) or (host.startswith("docs.") and publisher and
                                                         re.search(r"\b(api|reference|guide|documentation)\b", title)):
        return DOCS
    if label in ("government", "government report", GOV.lower()) or (
        host.endswith((".gov", ".gov.uk", ".gov.in", ".gov.au")) and
        (publisher or re.search(r"\b(report|statistics|guidance|bulletin|survey|data)\b", title + " " + path))
    ):
        return GOV
    if label in ("university", "institutional", INSTITUTION.lower()) or (
        host.endswith((".edu", ".ac.uk", ".ac.in")) and
        ("university" in publisher or "institute" in publisher or "/research/" in path)
    ):
        return INSTITUTION
    if on("reuters.com", "apnews.com", "bbc.com", "bbc.co.uk") and (title or publisher):
        return NEWS
    if label == NEWS.lower() and publisher:
        return NEWS
    if re.search(r"\b(buy now|book a demo|free trial|affiliate links?)\b", body, re.I):
        return COMMERCIAL
    return UNKNOWN
