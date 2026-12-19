"""Authenticated resource-management API."""
from __future__ import annotations

import json
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from threading import Lock
from urllib.parse import quote
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError

from api.auth import require_user
from config.settings import get_settings
from database import db
from uploads.storage import LocalResourceStorage, ResourceStorage, ResourceTooLarge, StagedObject
from uploads.validation import (
    UnsupportedResourceType, UploadValidationError, safe_original_filename, validate_content,
)

router = APIRouter(prefix="/resources", tags=["resources"])
_rate_lock = Lock()
_upload_timestamps: dict[str, deque[float]] = {}
_last_rate_prune = 0.0
ResourceStatus = Literal["uploaded", "processing", "processed", "partially_processed", "failed"]


class UploadBodyLimitMiddleware:
    """Cap the raw multipart request before Starlette spools its file parts."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (scope.get("type") != "http" or scope.get("method") != "POST"
                or scope.get("path") not in {"/resources", "/resources/"}):
            await self.app(scope, receive, send)
            return

        settings = get_settings()
        limit = (settings.resource_max_file_size_mb * 1024 * 1024
                 * settings.resource_max_attachments
                 + settings.resource_max_attachments * 1024 + 65536)
        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        content_length = headers.get(b"content-length")
        if content_length:
            try:
                if int(content_length) > limit:
                    await self._reject(send)
                    return
            except ValueError:
                pass

        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise _UploadBodyLimitExceeded
            return message

        try:
            await self.app(scope, limited_receive, send)
        except _UploadBodyLimitExceeded:
            await self._reject(send)

    @staticmethod
    async def _reject(send):
        body = json.dumps({"detail": "Upload request exceeds the configured total size limit."}).encode()
        await send({"type": "http.response.start", "status": 413, "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
        ]})
        await send({"type": "http.response.body", "body": body})


class _UploadBodyLimitExceeded(Exception):
    pass


class ResourceResponse(BaseModel):
    resource_id: str
    research_id: str | None
    original_filename: str
    mime_type: str
    file_size: int
    content_hash: str
    uploaded_at: str
    processing_status: ResourceStatus
    processing_error: str | None


class ResourceAssociation(BaseModel):
    research_id: str


class ResourceListResponse(BaseModel):
    resources: list[ResourceResponse]
    count: int


class ResourceStatusResponse(BaseModel):
    resource_id: str
    processing_status: ResourceStatus
    processing_error: str | None


def _storage() -> ResourceStorage:
    return LocalResourceStorage(get_settings().resource_storage_path)


def cleanup_incomplete_uploads() -> int:
    """Remove interrupted temporary files during application startup."""
    return _storage().cleanup_incomplete()


def _public(row: dict) -> dict:
    return {
        "resource_id": row["resource_id"],
        "research_id": row["research_id"],
        "original_filename": row["original_filename"],
        "mime_type": row["mime_type"],
        "file_size": row["file_size"],
        "content_hash": row["content_hash"],
        "uploaded_at": row["uploaded_at"],
        "processing_status": row["processing_status"],
        "processing_error": row["processing_error"],
    }


def _check_rate(user_id: str) -> None:
    global _last_rate_prune
    now = time.monotonic()
    cutoff = now - 60
    with _rate_lock:
        if now - _last_rate_prune >= 60:
            stale = [key for key, timestamps in _upload_timestamps.items()
                     if not timestamps or timestamps[-1] <= cutoff]
            for key in stale:
                _upload_timestamps.pop(key, None)
            _last_rate_prune = now
        attempts = _upload_timestamps.setdefault(user_id, deque())
        while attempts and attempts[0] <= cutoff:
            attempts.popleft()
        if not attempts:
            _upload_timestamps.pop(user_id, None)
            attempts = deque()
            _upload_timestamps[user_id] = attempts
        if len(attempts) >= get_settings().resource_uploads_per_minute:
            raise HTTPException(status_code=429, detail="Upload rate limit exceeded. Try again shortly.")
        attempts.append(now)


def _cleanup_uploads(storage: ResourceStorage, staged: list[StagedObject], promoted: list[str]) -> None:
    for key in promoted:
        try:
            storage.delete(key)
        except (OSError, ValueError):
            pass
    for item in staged:
        storage.discard(item)


@router.post("", status_code=201, response_model=ResourceListResponse)
def upload_resources(
    request: Request,
    files: list[UploadFile] = File(...),
    research_id: str | None = Form(default=None),
    user: dict[str, str] = Depends(require_user),
) -> dict:
    """Upload one or more validated files as a single all-or-nothing batch."""
    settings = get_settings()
    if not files:
        raise HTTPException(status_code=422, detail="At least one file is required.")
    if len(files) > settings.resource_max_attachments:
        raise HTTPException(status_code=413, detail="Too many attachments in one upload.")
    _check_rate(user["user_id"])
    if research_id is not None:
        if len(research_id) > 128 or not db.owns_research_session(research_id, user["user_id"]):
            raise HTTPException(status_code=404, detail="Research session not found.")

    storage = _storage()
    staged: list[StagedObject] = []
    promoted: list[str] = []
    rows: list[dict] = []
    seen_hashes: set[str] = set()
    try:
        for upload in files:
            try:
                filename = safe_original_filename(upload.filename)
            except UploadValidationError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from None
            try:
                item = storage.stage(upload.file, settings.resource_max_file_size_mb * 1024 * 1024)
            except ResourceTooLarge:
                raise HTTPException(status_code=413, detail="A file exceeds the configured size limit.") from None
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from None
            staged.append(item)
            try:
                content = validate_content(
                    item.path,
                    filename,
                    upload.content_type,
                    max_image_dimension=settings.resource_max_image_dimension,
                    max_image_pixels=settings.resource_max_image_pixels,
                    max_pdf_pages=settings.resource_max_pdf_pages,
                )
            except UnsupportedResourceType as exc:
                raise HTTPException(status_code=415, detail=str(exc)) from None
            except UploadValidationError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from None

            if item.sha256 in seen_hashes or db.get_resource_by_hash(user["user_id"], item.sha256):
                raise HTTPException(status_code=409, detail="An identical file already exists in your account.")
            seen_hashes.add(item.sha256)
            resource_id = str(uuid.uuid4())
            key = storage.promote(item, resource_id, content.extension)
            promoted.append(key)
            rows.append({
                "resource_id": resource_id,
                "owner_id": user["user_id"],
                "research_id": research_id,
                "original_filename": filename,
                "mime_type": content.mime_type,
                "file_size": item.size,
                "storage_location": key,
                "content_hash": item.sha256,
                "uploaded_at": datetime.now(timezone.utc).isoformat(),
                "processing_status": "uploaded",
                "processing_error": None,
            })
        db.create_resources(rows)
    except HTTPException:
        _cleanup_uploads(storage, staged, promoted)
        raise
    except IntegrityError:
        _cleanup_uploads(storage, staged, promoted)
        raise HTTPException(status_code=409, detail="An identical file already exists in your account.") from None
    except Exception:
        _cleanup_uploads(storage, staged, promoted)
        raise HTTPException(status_code=500, detail="The upload could not be stored.") from None
    finally:
        for upload in files:
            upload.file.close()
    queue = getattr(request.app.state, "resource_ocr_queue", None)
    if queue is not None:
        for row in rows:
            queue.enqueue(row)
        # Reflect queue saturation or a very fast completion in the response.
        rows = [db.get_resource_for_owner(row["resource_id"], user["user_id"]) or row for row in rows]
    return {"resources": [_public(row) for row in rows], "count": len(rows)}


@router.get("", response_model=ResourceListResponse)
def list_resources(
    research_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: dict[str, str] = Depends(require_user),
) -> dict:
    if research_id is not None and not db.owns_research_session(research_id, user["user_id"]):
        raise HTTPException(status_code=404, detail="Research session not found.")
    rows = db.list_resources(user["user_id"], research_id=research_id, limit=limit, offset=offset)
    return {"resources": [_public(row) for row in rows], "count": len(rows)}


@router.get("/status", response_model=list[ResourceStatusResponse])
def resource_status_batch(
    resource_ids: list[str] = Query(min_length=1, max_length=20),
    user: dict[str, str] = Depends(require_user),
) -> list[dict]:
    """Read bounded processing states for resources owned by this account."""
    if len(set(resource_ids)) != len(resource_ids):
        raise HTTPException(status_code=422, detail="Resource IDs must be unique.")
    rows = [db.get_resource_for_owner(resource_id, user["user_id"]) for resource_id in resource_ids]
    if any(row is None for row in rows):
        raise HTTPException(status_code=404, detail="Resource not found.")
    return [{
        "resource_id": row["resource_id"],
        "processing_status": row["processing_status"],
        "processing_error": row["processing_error"],
    } for row in rows]


@router.get("/{resource_id}/status", response_model=ResourceStatusResponse)
def resource_status(resource_id: str, user: dict[str, str] = Depends(require_user)) -> dict:
    row = db.get_resource_for_owner(resource_id, user["user_id"])
    if row is None:
        raise HTTPException(status_code=404, detail="Resource not found.")
    return {
        "resource_id": row["resource_id"],
        "processing_status": row["processing_status"],
        "processing_error": row["processing_error"],
    }


@router.get("/{resource_id}/extraction")
def resource_extraction(resource_id: str, user: dict[str, str] = Depends(require_user)) -> dict:
    """Return the private structured OCR result for an owned resource."""
    row = db.get_resource_for_owner(resource_id, user["user_id"])
    if row is None:
        raise HTTPException(status_code=404, detail="Resource not found.")
    if row["processing_status"] in {"uploaded", "processing"}:
        raise HTTPException(status_code=409, detail="Resource processing is not complete.")
    extraction = db.get_resource_extraction(resource_id, user["user_id"])
    if extraction is None:
        if row["processing_status"] == "failed":
            raise HTTPException(status_code=409, detail="Resource processing failed.")
        raise HTTPException(status_code=404, detail="Extraction not found.")
    return {
        "resource_id": resource_id,
        "processing_status": row["processing_status"],
        **extraction,
    }


@router.post("/{resource_id}/process", response_model=ResourceStatusResponse, status_code=202)
def retry_resource_processing(
    resource_id: str,
    request: Request,
    user: dict[str, str] = Depends(require_user),
) -> dict:
    """Queue a retry for an owned resource whose previous processing failed."""
    if db.get_resource_for_owner(resource_id, user["user_id"]) is None:
        raise HTTPException(status_code=404, detail="Resource not found.")
    queue = getattr(request.app.state, "resource_ocr_queue", None)
    if queue is None:
        raise HTTPException(status_code=503, detail="Local resource processing is disabled.")
    row = db.claim_resource_retry(resource_id, user["user_id"])
    if row is None:
        raise HTTPException(status_code=409, detail="Only failed resources can be retried.")
    queue.enqueue(row)
    current = db.get_resource_for_owner(resource_id, user["user_id"]) or row
    return {
        "resource_id": current["resource_id"],
        "processing_status": current["processing_status"],
        "processing_error": current["processing_error"],
    }


@router.get("/{resource_id}", response_model=ResourceResponse)
def resource_metadata(resource_id: str, user: dict[str, str] = Depends(require_user)) -> dict:
    """Return metadata for one resource owned by the authenticated account."""
    row = db.get_resource_for_owner(resource_id, user["user_id"])
    if row is None:
        raise HTTPException(status_code=404, detail="Resource not found.")
    return _public(row)


@router.get("/{resource_id}/content")
def resource_content(resource_id: str, user: dict[str, str] = Depends(require_user)) -> StreamingResponse:
    row = db.get_resource_for_owner(resource_id, user["user_id"])
    if row is None:
        raise HTTPException(status_code=404, detail="Resource not found.")
    try:
        source = _storage().open(row["storage_location"])
    except (FileNotFoundError, ValueError):
        raise HTTPException(status_code=404, detail="Resource content not found.") from None

    def stream():
        try:
            while chunk := source.read(64 * 1024):
                yield chunk
        finally:
            source.close()

    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(row['original_filename'], safe='')}",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
        "Content-Length": str(row["file_size"]),
    }
    return StreamingResponse(stream(), media_type=row["mime_type"], headers=headers)


@router.put("/{resource_id}/research", response_model=ResourceResponse)
def associate_resource(
    resource_id: str,
    body: ResourceAssociation,
    user: dict[str, str] = Depends(require_user),
) -> dict:
    if len(body.research_id) > 128 or not db.owns_research_session(body.research_id, user["user_id"]):
        raise HTTPException(status_code=404, detail="Research session not found.")
    if not db.associate_resource(resource_id, user["user_id"], body.research_id):
        raise HTTPException(status_code=404, detail="Resource not found.")
    return _public(db.get_resource_for_owner(resource_id, user["user_id"]))


@router.delete("/{resource_id}/research", status_code=204)
def disassociate_resource(resource_id: str, user: dict[str, str] = Depends(require_user)) -> None:
    if not db.associate_resource(resource_id, user["user_id"], None):
        raise HTTPException(status_code=404, detail="Resource not found.")


@router.delete("/{resource_id}", status_code=204)
def delete_resource(resource_id: str, user: dict[str, str] = Depends(require_user)) -> None:
    key = db.delete_resource(resource_id, user["user_id"])
    if key is None:
        raise HTTPException(status_code=404, detail="Resource not found.")
    try:
        _storage().delete(key)
    except (OSError, ValueError):
        # Metadata is already gone, so the leftover private object cannot be served.
        raise HTTPException(status_code=500, detail="Resource metadata was removed but file cleanup failed.") from None
