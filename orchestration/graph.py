"""LangGraph workflow definition for multi-agent research."""
from __future__ import annotations

from typing import Callable, Literal

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from config.settings import get_settings
from orchestration.nodes import make_nodes
from orchestration.state import ResearchState


def build_graph(agent_overrides: dict[str, Callable] | None = None, *,
                start_at: Literal[
                    "planner", "claim_extraction", "fact_check",
                    "analysis", "writer", "paper_writer", "reviewer",
                ] = "planner"):
    """Compile shared research stages with a selectable report or paper output."""
    limit = get_settings().research_concurrency
    nodes = make_nodes(agent_overrides, limit=limit)
    graph = StateGraph(ResearchState)
    for name, node in nodes.items():
        graph.add_node(name, node)
    graph.add_edge(START, start_at)

    def distribute(state: ResearchState):
        # Workers only need their query, not a copy of every shared channel.
        return [Send("research_one", {"research_task": task}) for task in state["research_tasks"]] or "merge"

    graph.add_conditional_edges("planner", distribute, ["research_one", "merge"])
    graph.add_edge("research_one", "merge")
    graph.add_conditional_edges(
        "merge", lambda state: "extract_content" if state["research_findings"] else END, ["extract_content", END]
    )
    graph.add_edge("extract_content", "credibility")
    graph.add_edge("credibility", "analysis")
    graph.add_edge("analysis", "claim_extraction")
    graph.add_edge("claim_extraction", "fact_check")
    graph.add_conditional_edges(
        "fact_check",
        lambda state: "paper_writer" if state.get("output_format") == "ieee_paper" else "writer",
        ["writer", "paper_writer"],
    )
    graph.add_edge("writer", "reviewer")
    graph.add_edge("paper_writer", "reviewer")
    graph.add_conditional_edges(
        "reviewer",
        # The reviewer has already checked the limit and counted the approved rewrite.
        lambda state: ("paper_writer" if state.get("output_format") == "ieee_paper" else "writer")
        if state.get("review_needs_revision") else END,
        {"writer": "writer", "paper_writer": "paper_writer", END: END},
    )
    return graph.compile().with_config(max_concurrency=limit)
