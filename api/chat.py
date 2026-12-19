"""Authenticated direct-chat API. Chat does not implicitly start research jobs."""
from __future__ import annotations

import uuid
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from agents.chat import generate_chat_reply
from agents.common import GeminiAuthenticationError, GeminiGenerationError
from api.auth import require_user
from config.settings import get_settings
from database import db

router = APIRouter(prefix="/chat", tags=["chat"])
logger = logging.getLogger(__name__)


class MessageBody(BaseModel):
    content: str = Field(min_length=1, max_length=4000)


class StartConversationBody(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    resource_ids: list[str] = Field(default_factory=list, max_length=5)


class AttachResourcesBody(BaseModel):
    resource_ids: list[str] = Field(min_length=1, max_length=5)


def _message(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise HTTPException(status_code=422, detail="Message cannot be blank.")
    return cleaned


def _public_conversation(conversation: dict) -> dict:
    """Keep internal ownership metadata out of browser responses."""
    result = {key: value for key, value in conversation.items() if key != "owner_id"}
    result["messages"] = [
        {name: item for name, item in row.items() if name != "id"}
        for row in conversation["messages"]
    ]
    return result


def _require_provider() -> None:
    if not get_settings().gemini_api_key.strip():
        raise HTTPException(status_code=503, detail="Chat is not configured. Add GEMINI_API_KEY on the API host.")


async def _reply(history: list[dict], content: str, documents: list[dict] | None = None) -> str:
    try:
        return await run_in_threadpool(generate_chat_reply, history, content, documents or [])
    except GeminiAuthenticationError:
        logger.warning("chat_gemini_failure category=authentication status_code=401")
        raise HTTPException(status_code=503, detail="Gemini rejected the configured credentials. Check provider access in Settings.") from None
    except GeminiGenerationError as exc:
        logger.warning("chat_gemini_failure category=%s status_code=%s", exc.category, exc.status_code or "none")
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except TimeoutError:
        raise HTTPException(status_code=504, detail="The assistant took too long to respond. Try again.") from None
    except RuntimeError:
        raise HTTPException(status_code=503, detail="Chat is not configured on the API host.") from None
    except Exception:
        raise HTTPException(status_code=503, detail="The assistant is unavailable. Try again later.") from None


@router.get("/readiness")
async def chat_readiness(
    request: Request,
    user: dict[str, str] = Depends(require_user),
) -> dict[str, bool | int]:
    settings = get_settings()
    return {
        "available": bool(settings.gemini_api_key.strip()),
        "documents_available": bool(getattr(settings, "resource_ocr_enabled", False)
                                     and request.app.state.resource_ocr_queue is not None),
        "ocr_timeout_seconds": int(getattr(settings, "resource_ocr_timeout_seconds", 120)),
    }


@router.get("/conversations")
async def conversations(
    limit: int = 50,
    user: dict[str, str] = Depends(require_user),
) -> list[dict]:
    return db.list_conversations(user["user_id"], limit)


@router.post("/conversations")
async def start_conversation(
    body: StartConversationBody,
    user: dict[str, str] = Depends(require_user),
) -> dict:
    _require_provider()
    content = _message(body.message)
    resource_ids = list(dict.fromkeys(body.resource_ids))
    if len(resource_ids) != len(body.resource_ids):
        raise HTTPException(status_code=422, detail="Resource IDs must be unique.")
    documents = _owned_resource_context(resource_ids, user["user_id"])
    _require_processed_documents(documents)
    reply = await _reply([], content, documents)
    try:
        conversation = db.create_conversation_with_turn(
            str(uuid.uuid4()), user["user_id"], content, reply,
            resource_ids=resource_ids,
            max_resources=min(5, getattr(get_settings(), "resource_max_attachments", 5)),
        )
    except ValueError:
        raise HTTPException(status_code=404, detail="One of the attached resources is no longer available.") from None
    return _public_conversation(conversation)


@router.post("/conversations/blank")
async def create_blank_conversation(user: dict[str, str] = Depends(require_user)) -> dict:
    """Create a conversation shell so document upload and OCR can finish before prompting Gemini."""
    return _public_conversation(db.create_empty_conversation(str(uuid.uuid4()), user["user_id"]))


@router.get("/conversations/{conversation_id}")
async def get_conversation(
    conversation_id: str,
    user: dict[str, str] = Depends(require_user),
) -> dict:
    conversation = db.get_conversation(conversation_id, user["user_id"])
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return _public_conversation(conversation)


def _owned_resource_context(resource_ids: list[str], owner_id: str) -> list[dict]:
    """Load only OCR data for caller-owned resources."""
    rows = []
    for resource_id in resource_ids:
        resource = db.get_resource_for_owner(resource_id, owner_id)
        if resource is None:
            raise HTTPException(status_code=404, detail="Resource not found.")
        extraction = db.get_resource_extraction(resource_id, owner_id)
        rows.append({**resource, "data": extraction["data"] if extraction else None})
    return rows


def _require_processed_documents(documents: list[dict]) -> None:
    if any(row["processing_status"] in {"uploaded", "processing"} for row in documents):
        raise HTTPException(status_code=409, detail="Attached documents are still being processed locally.")
    if any(row["processing_status"] == "failed" for row in documents):
        raise HTTPException(status_code=409, detail="An attached document could not be processed. Retry it or remove it from this chat.")
    if any(row.get("data") is None for row in documents):
        raise HTTPException(status_code=409, detail="An attached document has no completed text extraction.")


@router.get("/conversations/{conversation_id}/resources")
async def conversation_resources(
    conversation_id: str,
    user: dict[str, str] = Depends(require_user),
) -> list[dict]:
    if db.get_conversation(conversation_id, user["user_id"]) is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return db.list_conversation_resources(conversation_id, user["user_id"])


@router.post("/conversations/{conversation_id}/resources")
async def attach_resources(
    conversation_id: str,
    body: AttachResourcesBody,
    user: dict[str, str] = Depends(require_user),
) -> list[dict]:
    if db.get_conversation(conversation_id, user["user_id"]) is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    if len(set(body.resource_ids)) != len(body.resource_ids):
        raise HTTPException(status_code=422, detail="Resource IDs must be unique.")
    result = db.attach_conversation_resources(
        conversation_id,
        user["user_id"],
        body.resource_ids,
        min(5, getattr(get_settings(), "resource_max_attachments", 5)),
    )
    if result in {"conversation_not_found", "resource_not_found"}:
        raise HTTPException(status_code=404, detail="Conversation or resource not found.")
    if result == "limit":
        raise HTTPException(status_code=409, detail="A chat can include up to five documents.")
    return db.list_conversation_resources(conversation_id, user["user_id"])


@router.delete("/conversations/{conversation_id}/resources/{resource_id}", status_code=204)
async def detach_resource(
    conversation_id: str,
    resource_id: str,
    user: dict[str, str] = Depends(require_user),
) -> None:
    if db.get_conversation(conversation_id, user["user_id"]) is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    if not db.detach_conversation_resource(conversation_id, user["user_id"], resource_id):
        raise HTTPException(status_code=404, detail="Attached resource not found.")


@router.post("/conversations/{conversation_id}/messages")
async def send_message(
    conversation_id: str,
    body: MessageBody,
    user: dict[str, str] = Depends(require_user),
) -> dict:
    _require_provider()
    conversation = db.get_conversation(conversation_id, user["user_id"])
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    content = _message(body.content)
    documents = db.conversation_resource_context(conversation_id, user["user_id"])
    _require_processed_documents(documents)
    reply = await _reply(conversation["messages"], content, documents)
    if not db.append_conversation_turn(conversation_id, user["user_id"], content, reply):
        raise HTTPException(status_code=404, detail="Conversation not found.")
    updated = db.get_conversation(conversation_id, user["user_id"])
    if updated is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return _public_conversation(updated)
