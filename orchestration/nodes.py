"""Graph node factory: agent logic stays outside LangGraph wiring."""
from __future__ import annotations

from datetime import datetime, timezone
from functools import cache
from inspect import Parameter, signature
from threading import BoundedSemaphore
from time import perf_counter
from typing import Callable

from langgraph.config import get_stream_writer

from agents.analyzer import analyze
from agents.claim_extraction import extract_claims
from agents.credibility import evaluate_sources
from agents.fact_checker import verify_claims
from agents.planner import create_plan
from agents.paper_writer import write_paper
from agents.researcher import merge_findings, research_task
from agents.reviewer import review_report
from agents.writer import write_report
from config.settings import get_settings
from orchestration.state import ResearchState, TaskProgress
from tools.content_extraction import enrich_sources
from tools.search import TavilyAuthenticationError, TavilyLimitError


@cache
def _worker_slots(limit: int) -> BoundedSemaphore:
    """Share the process budget across graphs built for simultaneous API sessions."""
    return BoundedSemaphore(limit)


def make_nodes(overrides: dict[str, Callable] | None = None, *, limit: int = 3) -> dict[str, Callable]:
    """Build nodes with optional test doubles for external service boundaries."""
    functions = {
        "planner": create_plan,
        "research": research_task,
        "extract_content": enrich_sources,
        "credibility": evaluate_sources,
        "analysis": analyze,
        "claim_extraction": extract_claims,
        "fact_check": verify_claims,
        "writer": write_report,
        "paper_writer": write_paper,
        "reviewer": review_report,
    }
    functions.update(overrides or {})
    slots = _worker_slots(limit)

    def planner_node(state: ResearchState) -> dict:
        plan = functions["planner"](state["user_query"], state.get("research_depth", "detailed"))
        unique = {}
        for query in plan.get("subtopics", []):
            task = " ".join(query.split())
            if task:
                unique.setdefault(task.casefold(), task)
        tasks = list(unique.values())
        return {
            "research_plan": {**plan, "subtopics": tasks},
            "research_tasks": tasks,
            "task_progress": {task: {"status": "pending"} for task in tasks},
            "research_started_at": datetime.now(timezone.utc).isoformat(),
            "agent_status": {"planner": "completed", "researcher": "running"},
        }

    def research_node(state: ResearchState) -> dict:
        task = state["research_task"]
        with slots:
            started = perf_counter()
            get_stream_writer()({"task_progress": {task: {"status": "running"}}})
            progress: TaskProgress = {"status": "failed"}
            try:
                result = functions["research"](task)
                progress = {"status": "completed", "source_count": len(result["findings"])}
            except TavilyAuthenticationError:
                progress["error"] = "Tavily rejected TAVILY_API_KEY (HTTP 401)."
            except TavilyLimitError:
                progress["error"] = "Tavily search limit reached."
            except TimeoutError:
                progress["error"] = "Search timed out."
            except Exception:
                # Provider exception text can include sensitive request details.
                progress["error"] = "Search failed."
            progress["duration_ms"] = round((perf_counter() - started) * 1000)
        patch = {"task_progress": {task: progress}}
        if progress["status"] == "completed":
            patch["search_results"] = [result]
        return patch

    def merge_node(state: ResearchState) -> dict:
        findings = merge_findings(state.get("search_results", []))
        elapsed = datetime.now(timezone.utc) - datetime.fromisoformat(state["research_started_at"])
        patch = {"research_findings": findings, "research_duration_ms": max(0, round(elapsed.total_seconds() * 1000))}
        failures = [p["error"] for p in state["task_progress"].values() if p["status"] == "failed"]
        if not findings:
            patch["agent_status"] = {"researcher": "failed", "workflow": "failed"}
            patch["errors"] = list(dict.fromkeys(failures)) or ["No sources found for the planned searches."]
        else:
            patch["agent_status"] = {"researcher": "partial" if failures else "completed", "extraction": "running"}
        return patch

    def extraction_node(state: ResearchState) -> dict:
        settings = get_settings()
        findings = state["research_findings"]
        stats, status = {}, "disabled"
        if settings.content_extraction_enabled:
            try:
                findings, stats = functions["extract_content"](findings, settings)
                status = "partial" if stats["failed"] else "completed"
            except Exception:
                findings = state["research_findings"]
                status = "skipped"
                stats = {"warning": "Content extraction unavailable. Original search results retained."}
        return {"research_findings": findings, "extraction_stats": stats,
                "agent_status": {"extraction": status, "credibility": "running"}}

    def credibility_node(state: ResearchState) -> dict:
        settings = get_settings()
        findings = state["research_findings"]
        status, summary = "disabled", {}
        if settings.source_credibility_enabled:
            try:
                findings, summary = functions["credibility"](state["user_query"], findings, settings)
                status = "partial" if summary["warnings"] else "completed"
            except Exception:
                status = "skipped"
                summary = {"warnings": ["Source evaluation unavailable. Using original search order."]}
        return {"research_findings": findings, "source_credibility": summary,
                "agent_status": {"credibility": status, "analysis": "running"}}

    def analysis_node(state: ResearchState) -> dict:
        analysis = functions["analysis"](state["user_query"], state.get("research_findings", []))
        return {"analysis": analysis,
                "agent_status": {"analysis": "completed", "claim_extraction": "running"}}

    def claim_extraction_node(state: ResearchState) -> dict:
        extraction = functions["claim_extraction"](
            state.get("analysis", {}), state.get("research_findings", [])
        )
        return {
            "atomic_claims": extraction["atomic_claims"],
            "non_factual_statements": extraction["non_factual_statements"],
            "agent_status": {"claim_extraction": "completed", "fact_checker": "running"},
        }

    def fact_node(state: ResearchState) -> dict:
        # Keep the Fact Checker interface and response schema unchanged while
        # directing it to the extracted atomic claims rather than compound notes.
        check_input = {"key_points": [row["claim"] for row in state.get("atomic_claims", [])]}
        claims = (functions["fact_check"](check_input, state.get("research_findings", []))
                  if check_input["key_points"] else [])
        output_stage = "paper_writer" if state.get("output_format") == "ieee_paper" else "writer"
        return {"verified_claims": claims,
                "agent_status": {"fact_checker": "completed", output_stage: "running"}}

    def writer_node(state: ResearchState) -> dict:
        report = functions["writer"](
            state["user_query"], state.get("analysis", {}), state.get("verified_claims", []),
            state.get("research_findings", []), state.get("review_feedback", ""),
        )
        return {"final_report": report, "agent_status": {"writer": "completed", "reviewer": "running"}}

    def paper_writer_node(state: ResearchState) -> dict:
        paper_writer = functions["paper_writer"]
        context = {
            "plan": state.get("research_plan", {}),
            "tasks": [{"task": task, **state.get("task_progress", {}).get(task, {})}
                      for task in state.get("research_tasks", [])],
            "depth": state.get("research_depth", "detailed"),
            "paper_details": state.get("paper_details", {}),
        }
        try:
            params = signature(paper_writer).parameters
            accepts_all = any(param.kind == Parameter.VAR_KEYWORD for param in params.values())
            writer_context = context if accepts_all else {key: value for key, value in context.items()
                                                           if key in params}
        except (TypeError, ValueError):
            writer_context = {}
        paper = paper_writer(
            state["user_query"], state.get("analysis", {}), state.get("verified_claims", []),
            state.get("research_findings", []), state.get("review_feedback", ""),
            **writer_context,
        )
        return {"final_paper": paper,
                "agent_status": {"paper_writer": "completed", "reviewer": "running"}}

    def reviewer_node(state: ResearchState) -> dict:
        reviewer = functions["reviewer"]
        context = {
            "plan": state.get("research_plan", {}),
            "tasks": [{"task": task, **state.get("task_progress", {}).get(task, {})}
                      for task in state.get("research_tasks", [])],
            "verified_claims": state.get("verified_claims", []),
            "analysis": state.get("analysis", {}),
            "depth": state.get("research_depth", "detailed"),
        }
        try:
            params = signature(reviewer).parameters
            accepts_all = any(param.kind == Parameter.VAR_KEYWORD for param in params.values())
            reviewer_context = context if accepts_all else {key: value for key, value in context.items()
                                                            if key in params}
        except (TypeError, ValueError):
            reviewer_context = {}
        is_paper = state.get("output_format") == "ieee_paper"
        artifact = state.get("final_paper", {}) if is_paper else state.get("final_report", {})
        args = (state["user_query"], artifact, state.get("research_findings", []))
        review = reviewer(*args, **reviewer_context)
        needs_revision = bool(review.get("needs_revision"))
        prior_revisions = state.get("revision_count", 0)
        can_revise = needs_revision and prior_revisions < 2
        count = prior_revisions + (1 if can_revise else 0)
        return {
            "review_feedback": "; ".join(review.get("feedback", [])),
            "coverage_evaluation": review.get("coverage_evaluation", {"summary": "", "aspects": []}),
            "review_needs_revision": can_revise,
            "revision_count": count,
            "agent_status": {"reviewer": "completed",
                             **({"paper_writer" if is_paper else "writer": "running"} if can_revise else {})},
        }

    return {
        "planner": planner_node,
        "research_one": research_node,
        "merge": merge_node,
        "extract_content": extraction_node,
        "credibility": credibility_node,
        "analysis": analysis_node,
        "claim_extraction": claim_extraction_node,
        "fact_check": fact_node,
        "writer": writer_node,
        "paper_writer": paper_writer_node,
        "reviewer": reviewer_node,
    }
