"""Evaluate merged findings once. Only closed-vocabulary hints can reach Gemini."""
from __future__ import annotations

import json
from collections import OrderedDict
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
from threading import Lock
from time import monotonic, perf_counter
from typing import Literal

from pydantic import BaseModel

from agents.common import invoke_json
from config.settings import Settings
from tools.credibility import COMPONENTS, VERSION, evaluate, rank, words
from tools.source_metadata import (
    COMMERCIAL, COMMUNITY, INDUSTRY, OPINION, UNKNOWN, classify, extract, text,
)

CACHE_TTL = 3600
CACHE_SIZE = 512
_cache: OrderedDict[bytes, tuple[float, dict]] = OrderedDict()
_lock = Lock()


def _lookup(key: bytes) -> dict | None:
    with _lock:
        if key in _cache:
            expires, value = _cache[key]
            if monotonic() < expires:
                _cache.move_to_end(key)
                return deepcopy(value)
            del _cache[key]
    return None


def _save(key: bytes, value: dict) -> None:
    with _lock:
        _cache[key] = (monotonic() + CACHE_TTL, deepcopy(value))
        _cache.move_to_end(key)
        if len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)


class Hint(BaseModel):
    index: int
    genre: Literal["commercial", "community", "industry", "commentary", "unknown"]


class Batch(BaseModel):
    hints: list[Hint]


GENRES = {"commercial": COMMERCIAL, "community": COMMUNITY, "industry": INDUSTRY,
          "commentary": OPINION, "unknown": UNKNOWN}
SIGNALS = set("editorial opinion column viewpoint personal discussion replies thread comments forum users "
              "market forecast industry survey report benchmark vendor sponsored product pricing blog".split())


def _hints(batch: dict[int, list[str]]) -> dict[int, str]:
    # No source strings, URLs, user input, scores or free-form model output.
    result = invoke_json(
        "Infer a possible publication genre from these unordered keyword sets. Return each integer "
        "index once. Use unknown when signals are insufficient or conflict. "
        + json.dumps(batch), Batch, timeout=15, max_retries=5,
    )
    hints = {}
    for hint in result.hints:
        if hint.index in batch and hint.index not in hints:
            hints[hint.index] = GENRES[hint.genre]
    return hints


def evaluate_sources(topic: str, findings: list[dict], settings: Settings) -> tuple[list[dict], dict]:
    started = perf_counter()
    today = datetime.now(timezone.utc).date()
    weights = settings.source_credibility_weights
    threshold = settings.source_credibility_min_score
    model = settings.model_name if settings.source_credibility_llm_enabled else None
    summary = {"version": VERSION, "evaluated_on": today.isoformat(), "min_score": threshold,
               "weights": dict(zip(COMPONENTS, weights)), "llm_calls": 0, "cache_hits": 0, "warnings": []}
    evaluated, pending = [], {}
    for index, source in enumerate(findings):
        meta = extract(source)
        body = (text(source.get("content")) or "") if meta["content_available"] else ""
        fingerprint = json.dumps([VERSION, topic, str(today), weights, model, meta, body], sort_keys=True)
        key = sha256(fingerprint.encode()).digest()
        result = _lookup(key)
        if result is not None:
            summary["cache_hits"] += 1
        else:
            kind = classify(meta, body)
            result = evaluate(topic, meta, body, kind, weights, today)
            signals = sorted(SIGNALS.intersection(words((meta["title"] or "") + " " + body)))
            if model and kind == UNKNOWN and body and meta["domain"] and not result["instruction_risk"] and signals:
                pending[index] = (key, signals)
            else:
                _save(key, result)
        evaluated.append({**source, **result})

    # One bounded request per run. Excess ambiguous items keep deterministic scores.
    if pending:
        batch = {i: signals for i, (_, signals) in list(pending.items())[:30]}
        summary["llm_calls"] = 1
        try:
            hints = _hints(batch)
        except Exception:
            hints = {}
        if len(hints) < len(pending):
            summary["warnings"].append("Some optional classifications were unavailable. Rule-based scores retained.")
        for i, kind in hints.items():
            row = evaluated[i]
            result = evaluate(topic, row["source_metadata"], text(row["content"]), kind, weights, today)
            result["evaluation_warnings"].append("Genre estimated by Gemini from limited keyword signals.")
            row.update(result)
            _save(pending[i][0], result)

    ranked = rank(evaluated, threshold)
    summary.update(evaluated=len(ranked), groups=len({r["evidence_group"] for r in ranked}),
                   duration_ms=round((perf_counter() - started) * 1000, 2))
    return ranked, summary
