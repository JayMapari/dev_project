"""Shared typed state and safe initializer for research workflows."""
from __future__ import annotations

import operator
from typing import Annotated, Any, Literal, TypedDict


def merge_status(left: dict[str, str], right: dict[str, str]) -> dict[str, str]:
    """Combine status updates emitted by sequential and parallel graph nodes."""
    return {**left, **right}


class TaskProgress(TypedDict, total=False):
    status: Literal["pending", "running", "completed", "failed"]
    duration_ms: int
    source_count: int
    error: str


def merge_tasks(left: dict[str, TaskProgress], right: dict[str, TaskProgress]) -> dict[str, TaskProgress]:
    """Each normalized query has one worker. Never mutate a prior state snapshot."""
    return {**left, **right}


class Source(TypedDict, total=False):
    url: str
    title: str
    content: str
    raw_content: str | None
    tavily_content: str | None
    author: str
    publisher: str
    description: str
    published_date: str
    canonical_url: str
    extraction: dict[str, Any]
    metadata: dict[str, Any]
    source_metadata: dict[str, Any]
    source_type: str
    credibility_score: float
    credibility_components: dict[str, int]
    credibility_explanation: str
    metadata_completeness: int
    evaluation_warnings: list[str]
    prioritized: bool
    instruction_risk: bool
    evidence_group: int
    duplicate_of: str


class ResearchState(TypedDict, total=False):
    research_id: str
    user_query: str
    research_depth: str
    research_plan: dict[str, Any]
    research_tasks: list[str]
    research_task: str
    task_progress: Annotated[dict[str, TaskProgress], merge_tasks]
    research_started_at: str
    research_duration_ms: int
    search_results: Annotated[list[dict[str, Any]], operator.add]
    research_findings: list[Source]
    extraction_stats: dict[str, Any]
    source_credibility: dict[str, Any]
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
        "task_progress": {},
        "search_results": [],
        "research_findings": [],
        "extraction_stats": {},
        "source_credibility": {},
        "analysis": {},
        "verified_claims": [],
        "final_report": {},
        "review_feedback": "",
        "review_needs_revision": False,
        "revision_count": 0,
        "agent_status": {},
        "errors": [],
    }
