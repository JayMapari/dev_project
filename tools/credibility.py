"""Versioned heuristic ranking. No network access or claim verification."""
from __future__ import annotations

import re
from datetime import date

from tools.source_metadata import (
    COMMERCIAL, COMMUNITY, DOCS, GOV, INDUSTRY, INSTITUTION, NEWS, OPINION, PEER,
    PREPRINT, UNKNOWN, canonical, text,
)

VERSION = "credibility-v1"
COMPONENTS = ("authority", "relevance", "evidence", "freshness", "independence")
AUTHORITY = {PEER: 75, GOV: 70, INSTITUTION: 65, DOCS: 65, NEWS: 55, PREPRINT: 45,
             INDUSTRY: 45, OPINION: 30, COMMERCIAL: 25, COMMUNITY: 20, UNKNOWN: 20}
COVERAGE = ("domain", "title", "author", "publisher", "publication_date", "search_relevance",
            "evidence", "methodology", "content_available")
INJECTION = re.compile(
    r"(?:ignore|forget|disregard|override)\b.{0,80}\b(?:instructions?|rules?|prompts?|above|previous)"
    r"|(?:system|developer)\s*(?:prompt|message|:)|(?:assign|give|rate|score)\b.{0,40}\b100\b"
    r"|(?:reveal|print|send)\b.{0,40}(?:secret|api key|password)", re.I | re.S,
)
STOP = set("the a an by for and or of on with to in how what is are does do about from research latest current".split())


def words(value: str) -> list[str]:
    return re.findall(r"\w+", value.casefold())


def freshness(topic: str, publication: str | None, today: date) -> tuple[int, str]:
    if not publication:
        return 40, "Publication date unavailable"
    age = today.year - int(publication[:4])
    if publication > today.isoformat():
        return 0, "Future publication date"
    if re.search(r"\b(latest|current|recent|today|breaking|prices?|trends?|updates?|versions?|news)\b", topic, re.I):
        return max(5, 100 - age * 30), "Time-sensitive topic"
    if re.search(r"\b(foundations?|foundational|history|historical|origins?|classic|seminal|theory|principles)\b", topic, re.I):
        return 85, "Foundational or historical topic, age penalty waived"
    return max(35, 100 - age * 6), "General topic"


def evaluate(topic: str, meta: dict, body: str, kind: str, weights: tuple[int, ...], today: date) -> dict:
    warnings = []
    missing = [k for k in COVERAGE if meta[k] is None or meta[k] is False]
    if missing:
        warnings.append("Missing " + ", ".join(k.replace("_", " ") for k in missing) + ".")
    if not meta["domain"]:
        warnings.append("Invalid or unavailable web address.")
    if kind == UNKNOWN:
        warnings.append("Publication type unclear.")
    if kind == PREPRINT:
        warnings.append("Preprint. Peer review has not been established.")
    authority = AUTHORITY[kind] + 10 * bool(meta["author"]) + 15 * bool(meta["publisher"])
    terms = set(words(topic)) - STOP
    matched = terms.intersection(words((meta["title"] or "") + " " + body))
    overlap = len(matched) / len(terms) if terms else 0
    retrieval = meta["search_relevance"]
    relevance = round(100 * overlap if retrieval is None else 80 * overlap + 20 * retrieval)
    if relevance < 25:
        warnings.append("Little direct topic overlap. Check relevance manually.")

    method = bool(meta["methodology"] or re.search(
        r"\b(methodology|methods|randomi[sz]ed|sample size|systematic review|control group|survey of)\b", body, re.I))
    support = bool(meta["evidence"] or meta["doi"] or re.search(
        r"\b(dataset|references|bibliography|confidence interval|doi:|n\s*=\s*\d+)", body, re.I))
    evidence = 20 * meta["content_available"] + 40 * method + 40 * support
    recent, context = freshness(topic, meta["publication_date"], today)
    if recent == 0:
        warnings.append(context + ".")
    sponsored = meta["sponsored"] or re.search(
        r"\b(sponsored (?:content|by|post)|affiliate links?|paid promotion|advertorial|buy now|free trial)\b",
        body + " " + (meta["disclosure"] or ""), re.I)
    independence = 50 + 20 * bool(meta["disclosure"]) + 15 * bool(meta["author"]) + 15 * bool(meta["publisher"])
    if kind in (INDUSTRY, COMMERCIAL) or sponsored:
        independence = min(independence, 15 if sponsored else 35)
        warnings.append("Potential commercial interest or sponsorship.")
    if not meta["content_available"]:
        evidence = 0
        warnings.append("No accessible excerpt. Check the original before citing.")
    suspect = bool(INJECTION.search(body) or any(INJECTION.search(v) for v in meta.values() if isinstance(v, str)))
    if suspect:
        warnings.append("Instruction-like text detected. Excluded from model evidence.")
        evidence = independence = 0
    components = dict(zip(COMPONENTS, (authority, relevance, evidence, recent, independence), strict=True))
    total = round(sum(value * weight for value, weight in zip(components.values(), weights, strict=True)) / 100, 1)
    explanation = (
        f"{kind}. Attribution includes {int(bool(meta['author'])) + int(bool(meta['publisher']))} of 2 fields. "
        f"Matched {len(matched)} of {len(terms)} topic terms"
        + (" with search relevance included. " if retrieval is not None else ". ")
        + f"Method signals {'present' if method else 'absent'}, supporting references or data "
          f"{'present' if support else 'absent'}. {context}. "
        + ("Suspicious instructions zeroed evidence and independence." if suspect else
           "Commercial signals reduce independence." if independence <= 35 else
           "Disclosure supplied." if meta["disclosure"] else "Independence uncertain without disclosure.")
    )
    return {
        "source_type": kind, "source_metadata": meta, "credibility_score": total,
        "credibility_components": components, "credibility_explanation": explanation,
        "metadata_completeness": round(100 * (len(COVERAGE) - len(missing)) / len(COVERAGE)),
        "evaluation_warnings": warnings, "instruction_risk": suspect,
    }


def rank(sources: list[dict], threshold: int) -> list[dict]:
    """Group canonical links, declared syndication and overlapping excerpts once per run."""
    for row in sources:
        meta = row["source_metadata"]
        row["prioritized"] = bool(
            row["credibility_score"] >= threshold and row["credibility_components"]["relevance"] >= 25
            and meta["domain"] and meta["content_available"] and not row["instruction_risk"]
        )
    sources.sort(key=lambda s: (s["prioritized"], s["credibility_components"]["relevance"] >= 25,
                                s["credibility_score"], s["credibility_components"]["relevance"]), reverse=True)

    # Union overlapping groups, always keeping the highest ranked representative.
    parents = list(range(len(sources)))

    def root(i):
        while parents[i] != i:
            i = parents[i]
        return i

    links, exact, excerpts = {}, {}, []
    for i, row in enumerate(sources):
        meta = row["source_metadata"]
        matches = {i}
        for link in (meta["url"], meta["canonical_url"], meta["syndicated_from"]):
            key = canonical(link)
            if key:
                matches.add(root(links.setdefault(key, i)))
        tokens = words(text(row.get("content")) or "")[:1500]
        if len(tokens) >= 4:
            matches.add(root(exact.setdefault(tuple(tokens), i)))
        shingles = {tuple(tokens[j:j + 4]) for j in range(len(tokens) - 3)}
        if len(tokens) >= 8:
            for j, other in excerpts:
                if len(shingles & other) >= 0.8 * len(shingles | other):
                    matches.add(root(j))
            excerpts.append((i, shingles))
        for match in matches:
            parents[match] = min(matches)
    for i, row in enumerate(sources):
        row["evidence_group"] = root(i) + 1
        if root(i) != i:
            row["duplicate_of"] = sources[root(i)]["url"]
            row["prioritized"] = False
            row["evaluation_warnings"].append("Possible duplicate or syndicated copy. Counts as one evidence group.")
    return sorted(sources, key=lambda row: bool(row.get("duplicate_of")))
