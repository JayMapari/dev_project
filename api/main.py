"""FastAPI endpoints for asynchronous research jobs."""
from __future__ import annotations

import asyncio
import uuid
from typing import Literal
from urllib.parse import quote

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException
from pydantic import BaseModel, Field

from agents.common import GeminiAuthenticationError, GeminiGenerationError
from config.settings import get_settings
from database import db
from orchestration.state import initial_state, merge_tasks


class ResearchRequest(BaseModel):
    """Validated research request."""

    topic: str = Field(min_length=3, max_length=500)
    depth: Literal["brief", "standard", "detailed"] = "detailed"


class ResearchAccepted(BaseModel):
    """Acknowledgement returned before the workflow finishes."""

    research_id: str
    status: str


def missing_provider_keys() -> list[str]:
    """Return only the names of unset credentials, never their values."""
    settings = get_settings()
    missing = []
    if not settings.gemini_api_key.strip():
        missing.append("GEMINI_API_KEY")
    if not settings.tavily_api_key.strip():
        missing.append("TAVILY_API_KEY")
    return missing


def retry_stage(session: dict) -> str | None:
    """Only late-stage failures have the checked evidence needed for a report retry."""
    payload = session["payload"]
    agents = payload.get("agent_status", {})
    if (session["status"] != "failed" or agents.get("fact_checker") != "completed"
            or not payload.get("research_findings") or "verified_claims" not in payload):
        return None
    if agents.get("reviewer") == "failed" and payload.get("final_report"):
        return "reviewer"
    if agents.get("writer") == "failed":
        return "writer"
    return None


def create_app() -> FastAPI:
    """Create an API application with the research endpoints."""
    application = FastAPI(title="Multi-Agent Research Assistant", version="0.1.0")

    @application.on_event("startup")
    async def initialize_database() -> None:
        db.init_db()

    async def run_research(research_id: str, topic: str, depth: str, *,
                           saved: dict | None = None, start_at: str = "planner") -> None:
        """Run graph work outside the event loop and persist stage updates."""
        def execute() -> None:
            state = saved if saved is not None else initial_state(research_id, topic, depth)
            state["agent_status"].pop("workflow", None)
            state["agent_status"][start_at] = "running"
            state["errors"] = []
            db.update_session(research_id, status="running", stage=start_at, payload=state)
            try:
                from orchestration.graph import build_graph

                graph = build_graph(start_at=start_at) if saved is not None else build_graph()
                # Consume all worker notifications here. Workers never touch SQLite.
                for mode, updates in graph.stream(state, stream_mode=["updates", "custom"]):
                    if mode == "custom":
                        updates = {"research_one": updates}
                    for stage, patch in updates.items():
                        for key, value in patch.items():
                            if key in {"search_results", "errors"}:
                                state[key] = state.get(key, []) + value
                            elif key == "agent_status":
                                state[key] = {**state.get(key, {}), **value}
                            elif key == "task_progress":
                                state[key] = merge_tasks(state["task_progress"], value)
                            else:
                                state[key] = value
                        db.update_session(research_id, status="running", stage=stage, payload=state)
                status = "failed" if state["agent_status"].get("workflow") == "failed" else "completed"
                db.update_session(research_id, status=status, stage=status, payload=state)
            except Exception as exc:
                active = next((name for name, status in state["agent_status"].items()
                               if status == "running"), "workflow")
                if isinstance(exc, GeminiAuthenticationError):
                    message = (
                        "Gemini rejected the API key (HTTP 401). Update GEMINI_API_KEY privately "
                        "on the host, restart the API with the new setting and submit a new request."
                    )
                elif isinstance(exc, GeminiGenerationError):
                    message = str(exc)
                elif isinstance(exc, TimeoutError):
                    message = "A provider timed out. Try again later."
                else:
                    message = f"Research workflow failed ({type(exc).__name__})"
                state["errors"] = state.get("errors", []) + [f"{active.replace('_', ' ').capitalize()} — {message}"]
                for agent, status in state["agent_status"].items():
                    if status == "running":
                        state["agent_status"][agent] = "failed"
                state["agent_status"]["workflow"] = "failed"
                db.update_session(research_id, status="failed", stage="failed", payload=state)

        await asyncio.to_thread(execute)

    @application.get("/research/readiness")
    async def research_readiness() -> dict[str, list[str]]:
        return {"missing_keys": missing_provider_keys()}

    async def check_access(url: str, headers: dict[str, str]) -> dict[str, str]:
        """Return a credential verdict without exposing provider responses."""
        try:
            async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
                response = await client.get(url, headers=headers)
        except httpx.HTTPError:
            return {"status": "unknown"}
        if response.status_code == 200:
            return {"status": "accepted"}
        if response.status_code == 401:
            return {"status": "rejected"}
        return {"status": "unknown"}

    @application.get("/research/gemini-access")
    async def gemini_access() -> dict[str, str]:
        """Check the active key on demand without sending a research prompt."""
        settings = get_settings()
        if not settings.gemini_api_key.strip():
            return {"status": "rejected"}
        model = quote(settings.model_name.removeprefix("models/"), safe="")
        return await check_access(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}",
            {"x-goog-api-key": settings.gemini_api_key},
        )

    @application.get("/research/tavily-access")
    async def tavily_access() -> dict[str, str]:
        """Check the current search key without submitting a search."""
        key = get_settings().tavily_api_key
        if not key.strip():
            return {"status": "rejected"}
        return await check_access("https://api.tavily.com/usage", {"Authorization": f"Bearer {key}"})

    @application.post("/research", response_model=ResearchAccepted, status_code=202)
    async def start_research(request: ResearchRequest, background_tasks: BackgroundTasks) -> ResearchAccepted:
        topic = request.topic.strip()
        if len(topic) < 3:
            raise HTTPException(status_code=422, detail="Topic must contain at least 3 non-space characters")
        missing = missing_provider_keys()
        if missing:
            raise HTTPException(status_code=503, detail=f"Set {' and '.join(missing)} on the API host before starting research.")
        research_id = str(uuid.uuid4())
        db.create_session(research_id, topic, request.depth)
        background_tasks.add_task(run_research, research_id, topic, request.depth)
        return ResearchAccepted(research_id=research_id, status="queued")

    @application.post("/research/{research_id}/retry", response_model=ResearchAccepted, status_code=202)
    async def retry_report(research_id: str, background_tasks: BackgroundTasks) -> ResearchAccepted:
        session = db.get_session(research_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Research session not found")
        agent = retry_stage(session)
        if not agent:
            raise HTTPException(status_code=409, detail="Only failed report writing or review can be retried.")
        if not get_settings().gemini_api_key.strip():
            raise HTTPException(status_code=503, detail="Gemini is not configured on the host.")
        if not db.queue_report_retry(research_id, session["updated_at"], agent):
            raise HTTPException(status_code=409, detail="Session changed. Refresh the research status.")
        background_tasks.add_task(run_research, research_id, session["query"], session["depth"],
                                  saved=session["payload"], start_at=agent)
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
            "retry_stage": retry_stage(session),
            "research_plan": session["payload"].get("research_plan", {}),
            "task_progress": session["payload"].get("task_progress", {}),
            "research_started_at": session["payload"].get("research_started_at"),
            "research_duration_ms": session["payload"].get("research_duration_ms"),
            "sources": session["payload"].get("research_findings", []),
            "extraction_stats": session["payload"].get("extraction_stats", {}),
            "source_credibility": session["payload"].get("source_credibility", {}),
            "analysis": session["payload"].get("analysis", {}),
            "verified_claims": session["payload"].get("verified_claims", []),
            "errors": session["payload"].get("errors", []), "events": session["events"],
        }

    return application


app = create_app()
