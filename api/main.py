"""FastAPI endpoints for asynchronous research jobs."""
from __future__ import annotations

import asyncio
import uuid
from typing import Literal

from fastapi import BackgroundTasks, FastAPI, HTTPException
from pydantic import BaseModel, Field

from database import db
from orchestration.state import initial_state


class ResearchRequest(BaseModel):
    """Validated research request."""

    topic: str = Field(min_length=3, max_length=500)
    depth: Literal["brief", "standard", "detailed"] = "detailed"


class ResearchAccepted(BaseModel):
    """Acknowledgement returned before the workflow finishes."""

    research_id: str
    status: str


def create_app() -> FastAPI:
    """Create an API application with the research endpoints."""
    application = FastAPI(title="Multi-Agent Research Assistant", version="0.1.0")

    @application.on_event("startup")
    async def initialize_database() -> None:
        db.init_db()

    async def run_research(research_id: str, topic: str, depth: str) -> None:
        """Run graph work outside the event loop and persist stage updates."""
        def execute() -> None:
            state = initial_state(research_id, topic, depth)
            db.update_session(research_id, status="running", stage="planner", payload=state)
            try:
                from orchestration.graph import build_graph

                graph = build_graph()
                for updates in graph.stream(state, stream_mode="updates"):
                    for stage, patch in updates.items():
                        for key, value in patch.items():
                            if key in {"search_results", "errors"}:
                                state[key] = state.get(key, []) + value
                            elif key == "agent_status":
                                state[key] = {**state.get(key, {}), **value}
                            else:
                                state[key] = value
                        db.update_session(research_id, status="running", stage=stage, payload=state)
                db.update_session(research_id, status="completed", stage="completed", payload=state)
            except Exception as exc:
                state["errors"] = state.get("errors", []) + [f"Research workflow failed ({type(exc).__name__})"]
                state["agent_status"] = {**state.get("agent_status", {}), "workflow": "failed"}
                db.update_session(research_id, status="failed", stage="failed", payload=state)

        await asyncio.to_thread(execute)

    @application.post("/research", response_model=ResearchAccepted, status_code=202)
    async def start_research(request: ResearchRequest, background_tasks: BackgroundTasks) -> ResearchAccepted:
        topic = request.topic.strip()
        if len(topic) < 3:
            raise HTTPException(status_code=422, detail="Topic must contain at least 3 non-space characters")
        research_id = str(uuid.uuid4())
        db.create_session(research_id, topic, request.depth)
        background_tasks.add_task(run_research, research_id, topic, request.depth)
        return ResearchAccepted(research_id=research_id, status="queued")

    @application.get("/research/history")
    async def research_history(limit: int = 50) -> list[dict]:
        return db.list_sessions(limit)

    @application.get("/research/{research_id}/report")
    async def research_report(research_id: str) -> dict:
        session = db.get_session(research_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Research session not found")
        if session["status"] != "completed":
            raise HTTPException(status_code=409, detail=f"Report is not ready (status: {session['status']})")
        return session["payload"].get("final_report", {})

    @application.get("/research/{research_id}")
    async def research_status(research_id: str) -> dict:
        session = db.get_session(research_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Research session not found")
        return {
            "research_id": session["research_id"], "query": session["query"],
            "depth": session["depth"], "status": session["status"], "stage": session["stage"],
            "agent_status": session["payload"].get("agent_status", {}),
            "research_plan": session["payload"].get("research_plan", {}),
            "sources": session["payload"].get("research_findings", []),
            "analysis": session["payload"].get("analysis", {}),
            "verified_claims": session["payload"].get("verified_claims", []),
            "errors": session["payload"].get("errors", []), "events": session["events"],
        }

    return application


app = create_app()
