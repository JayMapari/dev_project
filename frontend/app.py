"""Streamlit dashboard for launching and reviewing research sessions."""
from __future__ import annotations

import os
from datetime import datetime, timezone

import requests
import streamlit as st

from tools.source_metadata import domain

API_URL = os.getenv("RESEARCH_API_URL", "http://localhost:8000")


def api_get(path: str):
    """Fetch JSON from the local API with a bounded timeout."""
    response = requests.get(f"{API_URL}{path}", timeout=10)
    response.raise_for_status()
    return response.json()


def show_research_tasks(result: dict) -> None:
    """Render the search phase separately from total workflow time."""
    tasks = result.get("task_progress", {})
    if not tasks:
        return
    completed = sum(row["status"] == "completed" for row in tasks.values())
    failed = sum(row["status"] == "failed" for row in tasks.values())
    finished = completed + failed
    duration = result.get("research_duration_ms")
    if duration is None and result.get("research_started_at"):
        start = datetime.fromisoformat(result["research_started_at"])
        duration = max(0, (datetime.now(timezone.utc) - start).total_seconds() * 1000)

    st.markdown("**Research tasks**")
    st.progress(finished / len(tasks), text=f"{finished} of {len(tasks)} finished")
    summary = f"{completed} completed · {failed} failed"
    if duration is not None:
        summary += f" · {duration / 1000:.2f} seconds in search"
    st.caption(summary)
    if failed and result.get("sources"):
        st.warning("Some searches failed. Only the available sources are used for analysis.")
    with st.expander("Search details", expanded=bool(failed) or finished < len(tasks)):
        for task, row in tasks.items():
            details = [row["status"].capitalize()]
            if "duration_ms" in row:
                details.append(f"{row['duration_ms'] / 1000:.2f}s")
            if "source_count" in row:
                details.append(f"{row['source_count']} sources")
            if row.get("error"):
                details.append(row["error"])
            st.text(f"{task}\n{' · '.join(details)}")


def source_link(source: dict) -> None:
    url = source.get("url")
    st.text(source.get("title") or "Untitled source")
    if domain(url):
        st.link_button("Open " + domain(url), url)
    else:
        st.caption("Web address unavailable or invalid")


def show_extraction(result: dict) -> None:
    stats = result.get("extraction_stats")
    if not stats:
        return
    if stats.get("warning"):
        st.warning(stats["warning"])
        return
    st.subheader("Content extraction")
    attempts, successes, failures = st.columns(3)
    attempts.metric("Pages attempted", stats["attempted"])
    successes.metric("Successful extractions", stats["successful"])
    failures.metric("Failed extractions", stats["failed"])
    metadata, duration, cached = st.columns(3)
    metadata.metric("Metadata fields recovered", stats["metadata_recovered"])
    duration.metric("Extraction duration", f"{stats['duration_ms'] / 1000:.3f} s")
    cached.metric("Cache hits", stats["cache_hits"])
    st.caption(f"{stats['tavily_reused']} used Tavily content · {stats['skipped']} skipped · "
               "Attempts include reused and cached pages.")
    if stats["failed"]:
        with st.expander("Pages that kept their original search results"):
            for row in result.get("sources", []):
                details = row.get("extraction", {})
                if details.get("status") == "failed":
                    st.text(f"{row.get('title') or row.get('url')} — {details['reason']}")


def show_credibility(result: dict) -> None:
    summary = result.get("source_credibility") or {}
    rows = [r for r in result.get("sources", []) if r.get("credibility_score") is not None]
    if not rows:
        for warning in summary.get("warnings", []):
            st.warning(warning)
        if result.get("sources"):
            with st.expander("Collected sources"):
                for source in result["sources"]:
                    source_link(source)
        return

    st.subheader("Source Credibility")
    st.caption("Heuristic scores guide reading order. They measure neither statistical confidence nor factual accuracy.")
    for warning in summary.get("warnings", []):
        st.warning(warning)
    total, priority, groups = st.columns(3)
    total.metric("Evaluated sources", len(rows))
    priority.metric("Prioritized", sum(bool(r.get("prioritized")) for r in rows))
    groups.metric("Evidence groups", summary.get("groups", len(rows)))
    st.caption(f"Priority starts at {summary['min_score']}/100 for relevant, accessible sources. "
               f"Evaluation took {summary['duration_ms']} ms · {summary['version']}")
    st.markdown("**Score distribution**")
    for column, lower in zip(st.columns(5), range(0, 100, 20)):
        count = sum(lower <= r["credibility_score"] < lower + 20 or
                    (lower == 80 and r["credibility_score"] == 100) for r in rows)
        label = f"{lower}–< {lower + 20}" if lower < 80 else "80–100"
        column.progress(count / len(rows), text=f"{label} · {count}")
    st.dataframe([
        {"Rank": i, "Score": r["credibility_score"], "Classification": r["source_type"],
         "Title": r.get("title") or "Untitled", "Group": r["evidence_group"],
         "Source": r["url"] if domain(r.get("url")) else None}
        for i, r in enumerate(rows, 1)
    ], hide_index=True, column_config={"Source": st.column_config.LinkColumn("Source", display_text="Open")})
    with st.expander("Inspect scores and missing metadata"):
        choice = st.selectbox("Source rank", range(len(rows)),
                              format_func=lambda i: f"{i+1} · {rows[i]['credibility_score']}/100 · {rows[i].get('title') or rows[i]['url']}",
                              key="source_" + result["research_id"])
        selected = rows[choice]
        source_link(selected)
        st.text(selected["credibility_explanation"])
        st.caption(f"Metadata completeness {selected['metadata_completeness']}%")
        st.dataframe([{"Component": k.capitalize(), "Score": v, "Weight (%)": summary["weights"][k]}
                      for k, v in selected["credibility_components"].items()], hide_index=True)
        for warning in selected["evaluation_warnings"]:
            st.warning(warning)
        st.json(selected["source_metadata"])
        if selected.get("extraction"):
            st.json(selected["extraction"])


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
            "extraction": "Extracting article text and missing metadata",
            "credibility": "Evaluating source quality and grouping syndicated coverage",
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
    show_research_tasks(result)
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
        show_extraction(result)
        show_credibility(result)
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
                source_link(ref)
        elif result.get("errors"):
            retry = result.get("retry_stage")
            errors = result["errors"]
            if retry and errors == ["Research workflow failed (RuntimeError)"]:
                # Older sessions did not record a provider-specific reason.
                step = "Report writing" if retry == "writer" else "Report review"
                st.error(f"{step} stopped before completion. This session did not record the exact cause.")
            else:
                st.error("\n".join(errors))
            if retry in ("writer", "reviewer"):
                st.caption("Retry uses Gemini with the saved research. No searches or downloads are repeated.")
                label = "Retry report writing" if retry == "writer" else "Retry report review"
                if st.button(label, type="primary"):
                    response = requests.post(f"{API_URL}/research/{research_id}/retry", timeout=10)
                    response.raise_for_status()
                    st.rerun()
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
