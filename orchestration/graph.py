"""LangGraph workflow definition for multi-agent research."""
from __future__ import annotations

from typing import Callable

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from orchestration.nodes import make_nodes
from orchestration.state import ResearchState


def build_graph(agent_overrides: dict[str, Callable] | None = None):
    """Compile the research graph with parallel research and bounded review loops."""
    nodes = make_nodes(agent_overrides)
    graph = StateGraph(ResearchState)
    for name, node in nodes.items():
        graph.add_node(name, node)
    graph.add_edge(START, "planner")

    def distribute(state: ResearchState):
        return [Send("research_one", {**state, "research_task": task}) for task in state["research_tasks"]]

    graph.add_conditional_edges("planner", distribute, ["research_one"])
    graph.add_edge("research_one", "merge")
    graph.add_edge("merge", "analysis")
    graph.add_edge("analysis", "fact_check")
    graph.add_edge("fact_check", "writer")
    graph.add_edge("writer", "reviewer")
    graph.add_conditional_edges(
        "reviewer",
        lambda state: "writer" if state.get("review_needs_revision") and state.get("revision_count", 0) < 2 else END,
        {"writer": "writer", END: END},
    )
    return graph.compile()
