"""Planner agent: turn a topic into bounded, searchable research tasks."""
from __future__ import annotations

from pydantic import BaseModel, Field

from agents.common import invoke_json


class ResearchPlan(BaseModel):
    """Validated research outline returned by the planner."""

    topic: str
    subtopics: list[str] = Field(min_length=1, max_length=12)
    research_depth: str = "detailed"


def create_plan(topic: str, depth: str = "detailed") -> dict:
    """Create an outline; reject blank topics before invoking a provider."""
    topic = topic.strip()
    if not topic:
        raise ValueError("Research topic must not be empty")
    plan = invoke_json(
        "Create a focused research plan for the topic below. Return 4-8 distinct "
        "searchable subtopics, including background, evidence, applications, "
        f"challenges, and outlook when relevant. Depth: {depth}. Topic: {topic}",
        ResearchPlan,
    )
    return plan.model_copy(update={"topic": topic, "research_depth": depth}).model_dump()
