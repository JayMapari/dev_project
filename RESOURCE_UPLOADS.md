# Private resource uploads

Module 05.1.1 adds authenticated PDF and image storage for later evidence processing. Uploads remain private and are not sent to Gemini, search providers, or other external services.

## Storage and database

- `LocalResourceStorage` streams each request into a restricted temporary directory, hashes it, validates the content, then atomically promotes it to a generated key such as `objects/<resource-uuid>.pdf`.
- Compose mounts the named `resource_data` volume at `/data/resources`. It is separate from `sqlite_data`, `chroma_data`, and `postgres_data`; existing volumes are retained.
- Native runs use `RESOURCE_STORAGE_PATH` (default `storage/resources`). The storage protocol in `uploads/storage.py` is the boundary for a future S3 adapter; no cloud storage is configured here.
- The `resources` SQLAlchemy Core table stores ownership, optional research-session association, original filename, validated MIME type, byte size, generated storage key, SHA-256, upload time, processing status, and processing error. It stores no file bytes.
- Local extraction runs with Docling and RapidOCR inside the API container. The `resource_extractions` table stores bounded structured text, tables, Docling page/bounding-box provenance, engine version, completion time, and elapsed processing time. It does not store the original binary.
- Docker mounts `docling_model_cache` separately from uploaded files and the SQLite/ChromaDB/PostgreSQL volumes. It retains local model weights across API container rebuilds. Docling remote inference and external plugins are disabled; first use may download local model weights, but the uploaded file is processed inside the API container.
- `init_db()` creates this table in either supported database. SQLite remains the active application database in Compose. PostgreSQL compatibility uses the shared SQLAlchemy Core statements and the existing psycopg driver; it does not switch the active database or move data.
- New uploads begin in `uploaded` and enter the bounded local processing queue. They transition through `processing` to `processed`, `partially_processed`, or `failed` based on Docling's result. Queue and conversion failures are reported in `processing_error` without exception text, file paths, or document contents.

## API contract

All routes require the existing `folio_session` HttpOnly cookie and return `404` when the resource is absent or belongs to another account.

The dashboard reverse proxy exposes these routes under `/api/resources`; the FastAPI routes themselves use `/resources`.

| Method and path | Request | Result |
| --- | --- | --- |
| `POST /api/resources` | `multipart/form-data`, repeat `files` field; optional `research_id` field | `201` with `{ "resources": [...], "count": n }` |
| `GET /api/resources?research_id=...&limit=50&offset=0` | Optional owned research session and bounded pagination | `200` with `{ "resources": [...], "count": n }`; count is the returned page size |
| `GET /api/resources/{resource_id}` | None | One metadata object |
| `GET /api/resources/{resource_id}/status` | None | `{ "resource_id", "processing_status", "processing_error" }` |
| `GET /api/resources/{resource_id}/extraction` | None | `200` with owner-scoped extracted text and Docling structure/provenance; `409` while processing or after failure |
| `POST /api/resources/{resource_id}/process` | None | `202` queues a retry only when the previous attempt failed; ownership is checked |
| `GET /api/resources/{resource_id}/content` | None | Original bytes as a private attachment (`nosniff`, `no-store`) |
| `PUT /api/resources/{resource_id}/research` | JSON `{ "research_id": "..." }` | Updated metadata for an owned research session |
| `DELETE /api/resources/{resource_id}/research` | None | `204`; detach from its research session |
| `DELETE /api/resources/{resource_id}` | None | `204`; remove metadata and stored object |

Metadata fields are `resource_id`, `research_id`, `original_filename`, `mime_type`, `file_size`, `content_hash`, `uploaded_at`, `processing_status`, and `processing_error`. Storage keys and local paths are never returned.

Default limits are 20 MiB per file, five files per request, 10,000 pixels per image edge, 40 million image pixels, 500 uploaded PDF pages, and 10 upload requests per user per minute. OCR processes at most 30 PDF pages by default, with a 120 second Docling document deadline, one worker, eight queued files, and a one-million-character output cap. Configure these with `RESOURCE_OCR_ENABLED`, `RESOURCE_OCR_MAX_PAGES`, `RESOURCE_OCR_TIMEOUT_SECONDS`, `RESOURCE_OCR_CONCURRENCY`, `RESOURCE_OCR_QUEUE_SIZE`, `RESOURCE_OCR_MAX_OUTPUT_CHARS`, and `RESOURCE_OCR_LANGUAGE`. Uploaded PDFs above the OCR page limit remain stored but transition to `failed` with a safe explanation. If increasing the per-request file limits, also raise the reverse proxy's `client_max_body_size` in `web/nginx.conf`.

The extraction payload labels text items as `native_pdf_text`, `docling_ocr`, or `ocr_or_unmatched_pdf_text` when the PDF's native text layer and recognized output cannot be matched confidently. Table items preserve Docling's cell structure and page provenance; page summaries report where native PDF text existed and Docling's PDF-aware OCR filled image-only or uncovered regions. Every extraction is marked `untrusted_uploaded_document` for downstream use. OCR extracts visible text; it does not describe non-text images or charts.

## Validation and access controls

The upload handler strips path components from display filenames and never uses them for storage. It requires extension, declared MIME type, file signature, and a successful parser check to agree. It rejects encrypted or empty PDFs, corrupt files, animated images, excessive image dimensions/pixels, and over-limit uploads. SHA-256 duplicates are rejected within the same user's account; the database uniqueness constraint closes concurrent duplicate-upload races.

Every list, metadata, status, content, association, and deletion query scopes by the authenticated owner. Research associations also require the requesting user to own the session. Stored objects use generated UUID names, restrictive local permissions, safe-key validation, and private API streaming. Uploaded content is never executed. Startup removes abandoned temporary upload files older than one hour, leaving active uploads from other workers alone.

The rate limiter is in process memory and is suitable for the current single API container/worker. Multi-replica deployments should replace it with a shared limiter. Deletion removes the database row first; if local file deletion fails, an unreachable private orphan can remain for operator cleanup.

## Run and verify

From the repository root:

```powershell
docker compose config -q
docker compose up -d --build api dashboard
docker compose ps
docker compose logs --tail 100 api
```

The API image has `resource_data` and `docling_model_cache` mounted persistently. To inspect the configured API service without replacing any database containers, use `docker compose config api`.

Run upload tests in the project virtual environment:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_resources.py -q
.\.venv\Scripts\python.exe -m pytest tests/test_resource_ocr.py -q
```

The normal OCR test run uses deterministic processor doubles. To run the slower local-model accuracy/performance fixtures (native and scanned PDFs, screenshot text, table image, rotated/low-resolution images, and mixed PDF pages), set `RUN_DOCLING_OCR_INTEGRATION=1` before running `tests/test_resource_ocr.py`. The first cold run downloads Docling's model weights; later API container runs reuse the `docling_model_cache` volume.

PostgreSQL schema compatibility is an opt-in integration test. With PostgreSQL healthy and the API container connected to the internal network, run:

```powershell
docker compose exec -e RUN_POSTGRES_INTEGRATION=1 api python -m pytest tests/test_resources.py -q -k postgres
```

No research history or database volumes are migrated or removed by these commands.
