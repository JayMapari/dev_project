"""Streamlit dashboard for launching and reviewing research sessions."""
from __future__ import annotations

import os
from datetime import datetime, timezone

import requests
import streamlit as st

API_URL = os.getenv("RESEARCH_API_URL", "http://localhost:8000")


def api_get(path: str):
    """Fetch JSON from the local API with a bounded timeout."""
    response = requests.get(f"{API_URL}{path}", timeout=10)
    response.raise_for_status()
    return response.json()


def show_activity(result: dict) -> None:
    """The API's stage is the last saved graph event. Agents report current work."""
    agents = result.get("agent_status", {})
    sources = result.get("sources", [])
    status = result["status"]
    if status == "running":
        current = next((name for name, value in agents.items() if value == "running"), None)
        messages = {
            "planner": "Gemini is planning the searches",
            "researcher": "Searching for sources",
            "analysis": "Gemini is analyzing the collected sources",
            "fact_checker": "Checking claims against the sources",
            "writer": "Writing the report",
            "reviewer": "Reviewing the report",
        }
        message = messages.get(current, "Preparing the next step")
        st.write(f"**Running** · {message}")
    elif status == "failed":
        failed = next((name for name, value in agents.items() if value == "failed" and name != "workflow"), None)
        st.write(f"**Failed** · {failed.replace('_', ' ')}" if failed else "**Failed**")
    else:
        st.write(f"**{status.capitalize()}**")

    details = []
    events = result.get("events", [])
    if events:
        start = datetime.fromisoformat(events[0]["created_at"])
        last = datetime.fromisoformat(events[-1]["created_at"])
        end = datetime.now(timezone.utc) if status in ("queued", "running") else last
        minutes, seconds = divmod(max(0, int((end - start).total_seconds())), 60)
        details.append(f"{minutes}m {seconds:02d}s elapsed")
    if sources:
        details.append(f"{len(sources)} sources")
    if status in ("queued", "running"):
        details.append("Checking every 3 seconds")
    if details:
        st.caption(" · ".join(details))
    if agents:
        with st.expander("Agent details"):
            st.json(agents)


st.set_page_config(page_title="Research Assistant", page_icon="🔎", layout="wide")
st.title("Multi-Agent AI Research Assistant")
st.caption("Plan, research, verify, and write with source-backed findings.")

try:
    missing_keys = api_get("/research/readiness")["missing_keys"]
except requests.RequestException:
    missing_keys = None
    st.warning("Could not check the research API. Check the connection and try again.")

ready = missing_keys is not None and not missing_keys
if missing_keys:
    names = " and ".join(f"`{name}`" for name in missing_keys)
    st.warning(
        f"Live research is paused. Set {names} privately in the host's `.env` file. "
        "For Docker, run `docker compose up -d --force-recreate --wait` in the project folder. "
        "Then check again and submit a new request."
    )
if not ready:
    st.button("Check again")

with st.form("new_research"):
    topic = st.text_input("Research topic", placeholder="e.g. Agentic AI in healthcare")
    depth = st.selectbox("Research depth", ["brief", "standard", "detailed"], index=2)
    submitted = st.form_submit_button("Start research", type="primary", disabled=not ready)

if submitted:
    if len(topic.strip()) < 3:
        st.error("Enter a topic with at least 3 characters.")
    else:
        try:
            response = requests.post(f"{API_URL}/research", json={"topic": topic, "depth": depth}, timeout=10)
            response.raise_for_status()
            research_id = response.json()["research_id"]
            st.session_state["research_id"] = research_id
        except requests.RequestException as exc:
            st.error(f"Could not start research: {exc}")

history = []
try:
    history = api_get("/research/history")
    st.subheader("Research history")
    if history:
        # The selected label can outlive a polling cycle. Show status only in progress.
        labels = {row["research_id"]: f"{row['query']} · {row['research_id'][:8]}" for row in history}
        st.selectbox("Choose a session", list(labels), format_func=labels.get, key="research_id")
    else:
        st.info("No research sessions yet.")
except requests.RequestException as exc:
    st.warning(f"API is unavailable at {API_URL}: {exc}")

research_id = st.session_state.get("research_id")
active = any(row["research_id"] == research_id and row["status"] in ("queued", "running") for row in history)


@st.fragment(run_every=3 if active else None)
def show_progress(research_id: str):
    st.subheader("Research progress")
    st.caption(f"Session: {research_id}")
    st.button("Refresh status")
    try:
        result = api_get(f"/research/{research_id}")
        if active and result["status"] not in ("queued", "running"):
            # Stop the timer once the job finishes.
            st.rerun()
        show_activity(result)
        if result.get("sources"):
            with st.expander("Collected sources"):
                for source in result["sources"]:
                    st.markdown(f"- [{source.get('title', 'Source')}]({source.get('url')})")
        if result["status"] == "completed":
            report = api_get(f"/research/{research_id}/report")
            st.subheader("Executive summary")
            st.write(report.get("executive_summary", ""))
            st.subheader("Research findings")
            for section in report.get("sections", []):
                st.markdown(f"### {section.get('title', 'Finding')}\n{section.get('content', '')}")
            st.subheader("Analysis")
            st.json(result.get("analysis", {}))
            st.subheader("Verified claims")
            st.json(result.get("verified_claims", []))
            st.subheader("References")
            for ref in report.get("references", []):
                st.markdown(f"- [{ref.get('title', ref.get('url'))}]({ref.get('url')})")
        elif result.get("errors"):
            st.error("\n".join(result["errors"]))
            if result.get("agent_status", {}).get("researcher") == "failed":
                if st.button("Check current Tavily key"):
                    check = api_get("/research/tavily-access")
                    if check["status"] == "accepted":
                        st.success("Tavily accepted the current key. Submit a new request to retry the search.")
                    elif check["status"] == "rejected":
                        st.error("Tavily rejected the active key. Update TAVILY_API_KEY in the host's .env file and recreate the API container.")
                    else:
                        st.warning("Could not confirm Tavily access. Check the network and try again.")
            if any("Gemini" in error and "401" in error for error in result["errors"]):
                if st.button("Check current Gemini key"):
                    check = api_get("/research/gemini-access")
                    if check["status"] == "accepted":
                        st.success("Google accepted the current key for model lookup. Submit a new request to try again.")
                    elif check["status"] == "rejected":
                        st.error("Google still rejects the active key. Replace it in the host's .env file and recreate the API container.")
                    else:
                        st.warning("Could not confirm Gemini access. Check the configured model and network, then retry.")
    except requests.RequestException as exc:
        st.error(f"Could not load research status: {exc}")


if research_id:
    show_progress(research_id)
