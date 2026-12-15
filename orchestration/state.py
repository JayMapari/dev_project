"""Shared typed state and safe initializer for research workflows."""
from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


def merge_status(left: dict[str, str], right: dict[str, str]) -> dict[str, str]:
    """Combine status updates emitted by sequential and parallel graph nodes."""
    return {**left, **right}


class ResearchState(TypedDict, total=False):
    research_id: str
    user_query: str
    research_depth: str
    research_plan: dict[str, Any]
    research_tasks: list[str]
    research_task: str
    search_results: Annotated[list[dict[str, Any]], operator.add]
    research_findings: list[dict[str, Any]]
    analysis: dict[str, Any]
    verified_claims: list[dict[str, Any]]
    final_report: dict[str, Any]
    review_feedback: str
    review_needs_revision: bool
    revision_count: int
    agent_status: Annotated[dict[str, str], merge_status]
    errors: Annotated[list[str], operator.add]


def initial_state(research_id: str, user_query: str, depth: str = "detailed") -> ResearchState:
    """Create fresh mutable containers for one research session."""
    return {
        "research_id": research_id,
        "user_query": user_query.strip(),
        "research_depth": depth,
        "research_plan": {},
        "research_tasks": [],
        "search_results": [],
        "research_findings": [],
        "analysis": {},
        "verified_claims": [],
        "final_report": {},
        "review_feedback": "",
        "review_needs_revision": False,
        "revision_count": 0,
        "agent_status": {},
        "errors": [],
    }
