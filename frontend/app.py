"""Streamlit dashboard for launching and reviewing research sessions."""
from __future__ import annotations

import os

import requests
import streamlit as st

API_URL = os.getenv("RESEARCH_API_URL", "http://localhost:8000")


def api_get(path: str):
    """Fetch JSON from the local API with a bounded timeout."""
    response = requests.get(f"{API_URL}{path}", timeout=10)
    response.raise_for_status()
    return response.json()


st.set_page_config(page_title="Research Assistant", page_icon="🔎", layout="wide")
st.title("Multi-Agent AI Research Assistant")
st.caption("Plan, research, verify, and write with source-backed findings.")

with st.form("new_research"):
    topic = st.text_input("Research topic", placeholder="e.g. Agentic AI in healthcare")
    depth = st.selectbox("Research depth", ["brief", "standard", "detailed"], index=2)
    submitted = st.form_submit_button("Start research", type="primary")

if submitted:
    if len(topic.strip()) < 3:
        st.error("Enter a topic with at least 3 characters.")
    else:
        try:
            response = requests.post(f"{API_URL}/research", json={"topic": topic, "depth": depth}, timeout=10)
            response.raise_for_status()
            research_id = response.json()["research_id"]
            st.session_state["research_id"] = research_id
            st.success(f"Research queued: {research_id}")
        except requests.RequestException as exc:
            st.error(f"Could not start research: {exc}")

try:
    history = api_get("/research/history")
    st.subheader("Research history")
    if history:
        options = {f"{row['query']} · {row['status']} · {row['research_id'][:8]}": row["research_id"] for row in history}
        selected = st.selectbox("Choose a session", list(options), index=0)
        st.session_state["research_id"] = options[selected]
    else:
        st.info("No research sessions yet.")
except requests.RequestException as exc:
    st.warning(f"API is unavailable at {API_URL}: {exc}")

research_id = st.session_state.get("research_id")
if research_id:
    st.subheader("Research progress")
    st.caption(f"Session: {research_id}")
    if st.button("Refresh status"):
        st.rerun()
    try:
        result = api_get(f"/research/{research_id}")
        st.write(f"**Status:** {result['status']} · **Stage:** {result['stage']}")
        st.json(result.get("agent_status", {}))
        st.write("**Collected sources**")
        for source in result.get("sources", []):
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
    except requests.RequestException as exc:
        st.error(f"Could not load research status: {exc}")
