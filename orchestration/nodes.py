"""Graph node factory: agent logic stays outside LangGraph wiring."""
from __future__ import annotations

from typing import Callable

from agents.analyzer import analyze
from agents.fact_checker import verify_claims
from agents.planner import create_plan
from agents.researcher import merge_findings, research_task
from agents.reviewer import review_report
from agents.writer import write_report
from orchestration.state import ResearchState


def make_nodes(overrides: dict[str, Callable] | None = None) -> dict[str, Callable]:
    """Build nodes with optional test doubles for external service boundaries."""
    functions = {
        "planner": create_plan,
        "research": research_task,
        "analysis": analyze,
        "fact_check": verify_claims,
        "writer": write_report,
        "reviewer": review_report,
    }
    functions.update(overrides or {})

    def planner_node(state: ResearchState) -> dict:
        plan = functions["planner"](state["user_query"], state.get("research_depth", "detailed"))
        tasks = plan.get("subtopics", [])
        return {"research_plan": plan, "research_tasks": tasks, "agent_status": {"planner": "completed", "researcher": "running"}}

    def research_node(state: ResearchState) -> dict:
        result = functions["research"](state["research_task"])
        return {"search_results": [result]}

    def merge_node(state: ResearchState) -> dict:
        findings = merge_findings(state.get("search_results", []))
        return {"research_findings": findings, "agent_status": {"researcher": "completed", "analysis": "running"}}

    def analysis_node(state: ResearchState) -> dict:
        analysis = functions["analysis"](state["user_query"], state.get("research_findings", []))
        return {"analysis": analysis, "agent_status": {"analysis": "completed", "fact_checker": "running"}}

    def fact_node(state: ResearchState) -> dict:
        claims = functions["fact_check"](state.get("analysis", {}), state.get("research_findings", []))
        return {"verified_claims": claims, "agent_status": {"fact_checker": "completed", "writer": "running"}}

    def writer_node(state: ResearchState) -> dict:
        report = functions["writer"](
            state["user_query"], state.get("analysis", {}), state.get("verified_claims", []),
            state.get("research_findings", []), state.get("review_feedback", ""),
        )
        return {"final_report": report, "agent_status": {"writer": "completed", "reviewer": "running"}}

    def reviewer_node(state: ResearchState) -> dict:
        review = functions["reviewer"](state["user_query"], state.get("final_report", {}), state.get("research_findings", []))
        needs_revision = bool(review.get("needs_revision"))
        prior_revisions = state.get("revision_count", 0)
        can_revise = needs_revision and prior_revisions < 2
        count = prior_revisions + (1 if can_revise else 0)
        return {
            "review_feedback": "; ".join(review.get("feedback", [])),
            "review_needs_revision": can_revise,
            "revision_count": count,
            "agent_status": {"reviewer": "completed", **({"writer": "pending"} if can_revise else {})},
        }

    return {
        "planner": planner_node,
        "research_one": research_node,
        "merge": merge_node,
        "analysis": analysis_node,
        "fact_check": fact_node,
        "writer": writer_node,
        "reviewer": reviewer_node,
    }
