# Multi-Agent AI Research Assistant

A modular Python MVP that plans a research topic, runs independent Tavily searches in parallel with LangGraph, merges source records, analyzes evidence, checks claims, writes a cited report, and reviews it with at most two revisions.

## Requirements

- Python 3.11 or newer
- Gemini API key and Tavily API key for a live research run

The dependencies are pinned to stable releases available on December 15, 2026. LangGraph and current Streamlit releases require Python 3.11+.

## Shared Docker host

Use [the shared-host guide](SHARED_HOST.md) to run one API and one dashboard for both users. Docker publishes only the dashboard on the host's loopback address. Remote users reach it through a key-authenticated SSH tunnel. The API owns two persistent named volumes.

## Native setup

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Set `GEMINI_API_KEY` and `TAVILY_API_KEY` in `.env`. Never commit this file. The default SQLite database and Chroma data are stored under `storage/`.

## Native run

Start the API:

```powershell
python main.py
```

In a second terminal, start the dashboard:

```powershell
streamlit run frontend/app.py
```

The API docs are available at `http://127.0.0.1:8000/docs`. `POST /research` returns a research ID immediately; poll `GET /research/{research_id}` for stage, agent status, sources, and results, then fetch `GET /research/{research_id}/report` after completion.

## Test

```powershell
python -m pytest
```

Tests mock all LLM and web search boundaries. The graph integration test requires LangGraph from `requirements.txt`; no external API keys or network calls are needed.

## Project layout

- `agents/`: isolated planner, researcher, analyzer, fact checker, writer, and reviewer logic
- `orchestration/`: typed shared state, graph nodes, and LangGraph routing
- `tools/`: Tavily search, conservative page extraction, citation validation, and PDF text extraction
- `api/` and `frontend/`: FastAPI background workflow API and Streamlit dashboard
- `database/`: SQLite research session and execution history
- `memory/`: lazy Sentence Transformers and persistent ChromaDB adapters
- `tests/`: provider-independent unit and workflow tests

## Notes

- LLM verification labels are evidence assessments, not guarantees of truth. Findings retain source URLs through analysis, checks, report references, and UI display.
- Scraping accepts only public HTTP(S) targets, does not follow redirects, and respects inaccessible sites.
- Vector storage and PDF extraction are available as independent utilities; they are not on the initial live workflow path.
- For production use, move workflow execution to a durable queue and add authentication, quotas, and deployment-specific observability.
