"""Reviewer agent for completeness and citation coverage."""
from pydantic import BaseModel, Field

from agents.common import evidence_context, invoke_json


class Review(BaseModel):
    needs_revision: bool
    feedback: list[str] = Field(default_factory=list)


def review_report(topic: str, report: dict, findings: list[dict]) -> dict:
    """Review completeness, repetition, and references against known sources."""
    cited = {ref["url"] for ref in report.get("references", []) if ref.get("url")}
    context, _ = evidence_context(findings, cited=cited)
    return invoke_json(
        f"Review this report about {topic}. Check completeness, unsupported or "
        "uncited statements, and repetition. Ask for revision only for material "
        f"gaps. Report: {report}\nAvailable sources: {context}", Review,
    ).model_dump()
