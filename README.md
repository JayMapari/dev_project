# Multi-Agent AI Research Assistant

A modular Python MVP that plans a research topic, runs independent Tavily searches in parallel with LangGraph, merges source records, analyzes evidence, checks claims, writes a cited report, and reviews it with at most two revisions.

Database connectivity and migration notes are in [DATABASE.md](DATABASE.md).

## Requirements

- Python 3.11 or newer
- Node.js 20.19+ or 22.12+ for the web app
- Gemini API key and Tavily API key for a live research run

The API dependencies are pinned to stable releases available on December 15, 2026. The web app uses React and Vite.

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

In a second terminal, start the web app:

```powershell
cd web
npm ci
$env:RESEARCH_API_URL = "http://127.0.0.1:8000"
npm run dev
```

When using the Compose API with the Vite dev server, leave `RESEARCH_API_URL` unset. Vite then forwards `/api/*` through the loopback-only dashboard gateway at `http://127.0.0.1:8501`; FastAPI stays off the host network. For a native API started with `python main.py`, set `RESEARCH_API_URL` to `http://127.0.0.1:8000` as shown above.

Open `http://127.0.0.1:5173` and create an account or sign in. New research sessions are private to the signed-in account; older sessions without an account owner remain shared. The API docs are available at `http://127.0.0.1:8000/docs`; research endpoints require the account session.

## Chat and selected agents

The home composer opens in **Chat** mode for everyday questions and follow-up conversation. Chat uses the configured Gemini model directly and does not start planning, web search, fact checking, or report writing. Select **Research Agent** for a cited report or **Research Paper Agent** for an IEEE-style secondary-source paper draft. The paper option reuses the same planner, retrieval, claim checks, and reviewer, and replaces the standard report writer only for that session.

Paper requests use the existing `POST /research` endpoint with optional `output_format: "ieee_paper"`; omitted values retain the existing `"report"` behavior. A completed draft is available to its owner as structured JSON at `GET /research/{research_id}/paper` or as an actual downloadable PDF at `GET /research/{research_id}/paper.pdf`. The PDF uses US Letter pages, a centered title and author block, 10-point Times-style body text, two-column flow, Roman-numbered sections, an unreferenced abstract of at most 250 words, 3–5 Index Terms, and compact numbered references. The writer produces 5–7 relevant body sections, requires Introduction and Conclusion, and selects at most ten ranked source references without padding. **Regenerate draft** reuses the saved evidence and does not repeat web searches. These are IEEE-style student drafts; conference-specific submission requirements still apply, and drafts are not peer reviewed or accuracy-certified. The workspace also supports Markdown export and print preview.

On Windows, set `PAPER_FONT_HOST_DIR=C:/Windows/Fonts` in `.env` to embed the local Times New Roman font faces in generated PDFs. The font files are not copied into the repository. If they are unavailable, the API uses Liberation Serif, a metrically compatible fallback.

Chat requires only `GEMINI_API_KEY`; it does not require Tavily. Each completed turn is stored in the active SQLAlchemy database and scoped to the signed-in account. The title is derived from the first message without an extra model call. To bound model input, a reply receives at most the latest 20 prior messages and 24,000 characters of prior conversation, plus the new message. Chat messages are limited to 4,000 characters.

Chat also accepts the same private PDF and image uploads as the resource system. Docling extracts text locally; Chat waits for extraction before calling Gemini. It sends extracted text, not the original binary, with the question. Each chat can hold at most five attached documents. Page-aware excerpts are selected from the processed structure using question terms and are capped at 32,000 characters in total. The prompt treats document text as untrusted data and asks for filename/page references; those model-generated references are not independently verified. A partial or truncated extraction can miss relevant material, and this first version does not use embeddings or full-document semantic retrieval. The upload composer tells users that extracted text is sent to Gemini.

Authenticated chat endpoints:

| Method and path | Purpose |
| --- | --- |
| `GET /chat/readiness` | Returns whether Gemini is configured, without returning credentials. |
| `GET /chat/conversations?limit=50` | Lists the signed-in user's conversations. |
| `POST /chat/conversations` with `{"message":"..."}` | Creates a conversation and returns the first completed turn. |
| `POST /chat/conversations/blank` | Creates a conversation shell before a document upload and first message. |
| `GET /chat/conversations/{conversation_id}` | Returns one owned conversation and its messages. |
| `POST /chat/conversations/{conversation_id}/messages` with `{"content":"..."}` | Adds a user message and assistant reply using recent context. |
| `GET /chat/conversations/{conversation_id}/resources` | Lists attached resource metadata and processing state. |
| `POST /chat/conversations/{conversation_id}/resources` with `{"resource_ids":[...]}` | Attaches caller-owned resources to the chat. |
| `DELETE /chat/conversations/{conversation_id}/resources/{resource_id}` | Detaches a resource without deleting the private upload. |

`POST /chat/conversations` also accepts optional `resource_ids` with up to five completed resources for its first turn. `GET /resources/status?resource_ids=...` returns bounded processing states so the client can wait for local OCR without polling the database directly.

An unconfigured or unavailable Gemini provider returns a safe error, and a failed first reply does not leave an empty conversation row. A blank conversation is only created for the asynchronous document-upload flow so files can be processed before its first question is sent.

## Parallel research

Configure the API in the host's private `.env` file. Both settings have defaults.

| Setting | Default | Behavior |
| --- | --- | --- |
| `PARALLEL_RESEARCH_ENABLED` | `true` | Set to `false` for one search at a time. |
| `MAX_PARALLEL_RESEARCH_TASKS` | `3` | Positive integer shared by all sessions in one API process. |

After changing the settings, let current jobs finish. Restart the native API or run `docker compose up -d --no-build --wait api` with the updated image. Multiple API processes each have their own limit.

The planner's distinct queries run through LangGraph `Send`. Case and repeated whitespace are ignored for deduplication within one plan. Each worker reuses the Researcher Agent and has a 12-second Tavily request timeout. A timeout, connection failure or HTTP 500, 502, 503 or 504 gets one retry after 0.5 seconds. Authentication, quota and invalid-request failures receive no retries.

The dashboard and `GET /research/{research_id}` expose per-query `task_progress` and `research_started_at`. When all workers finish, `research_duration_ms` records the wall time from dispatch through merging, including queueing and retries. The coordinator alone saves updates to SQLite. Searches do not write to Chroma. One failed task leaves the other results available for analysis. If no usable sources remain, the job fails before analysis.

Run `python -m pytest -q -s tests/test_parallel_research.py` for offline checks, including a timing comparison with six simulated 100 ms searches. This measures the search phase only.

## Content extraction

The `extract_content` graph node runs after the search workers finish and merge their results. It enriches sources before credibility scoring. The original normalized Tavily records remain in `search_results`. The API returns enriched `sources` plus `extraction_stats`. Open **Content extraction** in a new session to see attempts, successes, failures, fields recovered, elapsed time and cache hits. Older sessions need no migration.

| API host setting | Default | Effect |
| --- | --- | --- |
| `CONTENT_EXTRACTION_ENABLED` | `true` | Set to `false` to skip enrichment and omit the extra Tavily options. |
| `EXTRACTION_MAX_CONCURRENCY` | `5` | Worker slots shared by sessions in one API process, from 1 to 32. |
| `EXTRACTION_MAX_PAGES` | `10` | Maximum distinct candidate pages per session, from 1 to 100. |
| `EXTRACTION_TIMEOUT_SECONDS` | `5` | Positive page deadline up to 60 seconds, including robots checks and redirects. |
| `EXTRACTION_BUDGET_SECONDS` | `12` | Positive total stage budget up to 120 seconds, including queue time. |

Compose supplies these defaults. Apply host overrides in the private `.env` after existing jobs finish with `docker compose up -d --no-build --wait api` on an updated image. For a fresh checkout run `docker compose up -d --build --wait`.

The existing Tavily call requests cleaned text and a publication date when available. Tavily dates can reflect updates. A supplied body is reused without a separate download. HTML goes through Trafilatura. Pages with short excerpts (under 600 characters) or missing title, author, publisher or publication date get priority. Fully populated records with sufficient content are skipped. Tracking parameters and fragments do not spend extra page slots within a session.

Successful attempts include cache hits and provider content reuse. Robots lookups and redirects count toward time, not the page count. The metadata counter counts newly populated title, author, publication date, publisher from site name, description and canonical URL fields. Existing attribution and citation URLs stay intact. The longer body is used up to the existing 12,000-character evidence window, with the original snippet retained. A failed attempt records a safe reason in `source.extraction` and leaves the search result available.

Direct downloads allow public HTTP and HTTPS on their standard ports. The client validates all DNS answers and connects to a validated address with the original hostname. It checks robots rules and each redirect destination, rejects HTTPS downgrades and caps redirects at three. It accepts at most 1,000,000 bytes of uncompressed HTML per page. It uses no login, browser scripting or alternate route around blocked content. Restrictions, login screens, paywall signals and suspected instructions can cause a page to be skipped. Detection is conservative and cannot identify every restriction or hostile instruction.

The API caches up to 256 successful extractions per process for 15 minutes, keyed by URL and supplied text. It caches robots policies separately for up to five minutes. Restarting clears both. Outstanding DNS or parsing work may finish after the session deadline, but cannot modify returned results. Provider search time precedes the extraction budget. Extra text can increase search latency, session storage and model input size.

Run `python -m pytest -q -s tests/test_extraction.py` for local HTML, mocked network, dashboard and workflow tests. The comparison runs the same five fixtures seven times per mode with simulated 25 ms downloads and mocked agents. It reports median graph and extraction times plus mean metadata completeness. It excludes real provider and database latency.

## Source credibility

After all searches merge, one LangGraph node ranks the collected sources before analysis. Open **Source Credibility** on a new session and expand **Inspect scores and missing metadata** to review any rank. The status API returns the annotated `sources` and a `source_credibility` summary. Existing sessions keep their saved order and results. No backfill or database migration runs.

| API host setting | Default | Behavior |
| --- | --- | --- |
| `SOURCE_CREDIBILITY_ENABLED` | `true` | Set to `false` to retain the original search order. |
| `SOURCE_CREDIBILITY_LLM_ENABLED` | `false` | Allow a single optional Gemini classification batch per session. |
| `SOURCE_CREDIBILITY_MIN_SCORE` | `60` | Integer priority threshold from 0 to 100. All scores remain visible. |
| `SOURCE_CREDIBILITY_WEIGHTS` | `25,25,25,15,10` | Five nonnegative integer percentages totaling 100, in the order below. |

Compose supplies the defaults automatically. To override them, edit the host's private `.env` and restart the API after current jobs finish. For a new checkout, run `docker compose up -d --build --wait` to pick up code changes.

### Reading the score

The score is a weighted average of five 0–100 heuristics. It guides reading order and cannot establish factual accuracy, statistical confidence, peer review or independence.

| Component | Default | Signals |
| --- | ---: | --- |
| Authority | 25% | Publication category and reported author and publisher. Publication-specific signals take precedence over broad host hints. |
| Relevance | 25% | Coverage of query terms in the title and excerpt. When available, Tavily relevance contributes 20% of this component. |
| Evidence | 25% | Available excerpt, method signals and supporting references or data. |
| Freshness | 15% | Strong age penalty for current topics, gentler decay for general topics and a fixed 85 for dated foundational or historical work. Missing dates receive 40 and future dates receive zero. |
| Independence | 10% | Attribution and disclosures, capped for industry, commercial or sponsored material. |

Priority also requires relevance of at least 25, a usable web address and an available excerpt without detected instructions. Metadata completeness reports coverage of nine fields including the domain, title, attribution, date, search score, evidence, methodology and available text. Unknown metadata stays empty. Credibility scoring uses the enriched records without further webpage requests.

Canonical URLs, explicit syndication, identical excerpts and high overlap of four-word sequences produce evidence groups. Each group counts at most once. Distinct excerpts stay together so contradictory observations remain available even below the cutoff. The downstream agents receive grouped evidence and priority hints. Claim verification still requires checking the text. The dashboard retains all merged URLs, including copies. The session payload also keeps the original search results.

### Optional classification and limits

Rules run first. For up to 30 ambiguous sources per run, Gemini can suggest a genre from a restricted list using only numeric IDs and predefined keywords. It receives no raw webpage text in this step and cannot set scores. A model failure leaves the rule-based scores in place. If the whole stage fails, analysis uses the original findings with a dashboard warning.

A thread-safe cache holds 512 evaluations per API process for up to one hour. Entries depend on the scoring version, UTC day, topic, source metadata, excerpt, weights and optional model. Grouping and priority are recalculated each run. Restarting clears the cache. Increment `VERSION` in `tools/credibility.py` when changing scoring rules.

The rules use English cues and short search excerpts. Missing or misleading metadata, paraphrased syndication, boilerplate and ambiguous topics can affect rankings. Detected instruction-like text is withheld from downstream models. Text filters cannot catch every adversarial phrase. Inspect original publications before relying on them.

Run `python -m pytest -q -s tests/test_credibility.py tests/test_credibility_benchmark.py` for offline checks. The benchmark compares the same three synthetic topics and 15 graded records with scoring off and on. Precision at three counts directly relevant results. Normalized discounted cumulative gain at three rewards higher grades earlier. Timings cover the evaluator alone, excluding graph scheduling, database writes and provider latency. The fixture results do not estimate live report accuracy.

## Test

```powershell
python -m pytest
```

Tests mock all LLM and web search boundaries. The graph integration test requires LangGraph from `requirements.txt`; no external API keys or network calls are needed.

## End-to-end quality checks

Run the full offline regression suite plus Docker, Nginx, and chat DELETE proxy checks with:

```powershell
.\scripts\quality-check.ps1
```

The script validates Compose configuration, rebuilds and waits for the API and dashboard, checks the running Nginx configuration, runs `pytest` inside the API container, and sends an unauthenticated chat `DELETE` through Nginx. The proxy check expects FastAPI to return `401`; a Nginx `403` indicates the chat route is blocking the method. The suite stubs model calls and uses temporary SQLite databases, so it does not send test content to Gemini or modify persistent app data or volumes.

## Project layout

- `agents/`: isolated planner, researcher, analyzer, fact checker, writer, and reviewer logic
- `orchestration/`: typed shared state, graph nodes, and LangGraph routing
- `tools/`: Tavily search, conservative page extraction, citation validation, and PDF text extraction
- `api/` and `web/`: FastAPI background workflow API and React dashboard
- `frontend/`: legacy Streamlit dashboard
- `database/`: SQLite research session and execution history
- `memory/`: lazy Sentence Transformers and persistent ChromaDB adapters
- `tests/`: provider-independent unit and workflow tests

## Notes

- LLM verification labels are evidence assessments, not guarantees of truth. Findings retain source URLs through analysis, checks, report references, and UI display.
- The optional content extraction stage validates public HTTP(S) targets and redirect destinations.
- Vector storage and PDF extraction are available as independent utilities; they are not on the initial live workflow path.
- Research requests require a Folio account. Provider credentials and provider quotas remain shared by the API host; production deployments still need usage quotas and deployment-specific observability.
