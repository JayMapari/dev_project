"""End-to-end document chat regressions with all external model calls stubbed."""
from __future__ import annotations

import io
from datetime import datetime as RealDateTime, timezone
from pathlib import Path
from types import SimpleNamespace

import langchain_google_genai
import pytest
from fastapi.testclient import TestClient
from langchain_google_genai.chat_models import GoogleRateLimitError
from pypdf import PdfWriter

import agents.chat as chat_agent
import api.chat as chat_api
from agents.common import GeminiGenerationError
from api.main import create_app
from config.settings import get_settings
from database import db


def _pdf_bytes() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    target = io.BytesIO()
    writer.write(target)
    return target.getvalue()


@pytest.fixture
def signed_chat(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_BACKEND", "sqlite")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'quality.db').as_posix()}")
    monkeypatch.setenv("RESOURCE_STORAGE_PATH", str(tmp_path / "private-resources"))
    monkeypatch.setenv("RESOURCE_OCR_ENABLED", "false")
    monkeypatch.setenv("RESOURCE_MAX_FILE_SIZE_MB", "1")
    monkeypatch.setenv("RESOURCE_MAX_ATTACHMENTS", "5")
    monkeypatch.setenv("RESOURCE_MAX_PDF_PAGES", "10")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("APP_TIMEZONE", "Asia/Kolkata")
    get_settings.cache_clear()
    db.reset_engines()
    with TestClient(create_app()) as client:
        email = "owner@example.test"
        password = "safe-pass123"
        registered = client.post("/auth/register", json={
            "full_name": "Quality Owner", "email": email, "password": password,
        })
        assert registered.status_code == 200
        yield client, registered.json()["user_id"], email, password
    db.reset_engines()
    get_settings.cache_clear()


def _upload_pdf(client) -> tuple[dict, bytes]:
    content = _pdf_bytes()
    response = client.post(
        "/resources",
        files=[("files", ("application.pdf", content, "application/pdf"))],
    )
    assert response.status_code == 201
    return response.json()["resources"][0], content


def _store_fixture_extraction(resource_id: str, owner_id: str) -> None:
    text = "The application print date is 15-07-2026."
    data = {
        "schema": "docling-resource-extraction-v1",
        "source_mime_type": "application/pdf",
        "pages": [{"page_no": 1, "extraction_method": "native_text"}],
        "text": text,
        "document": {
            "texts": [{
                "text": text,
                "prov": [{"page_no": 1, "bbox": {"l": 0, "t": 0, "r": 1, "b": 1}}],
                "extraction_source": "native_pdf_text",
            }],
            "tables": [],
        },
    }
    assert db.save_resource_extraction(
        resource_id,
        owner_id,
        data=data,
        engine="docling",
        engine_version="fixture",
        processing_duration_ms=1,
        completed_at=RealDateTime.now(timezone.utc).isoformat(),
    )
    assert db.set_resource_status(resource_id, owner_id, "processed")


def test_upload_chat_detach_flow_keeps_private_original(signed_chat, monkeypatch):
    client, owner_id, _email, _password = signed_chat
    resource, original = _upload_pdf(client)
    assert resource["processing_status"] == "uploaded"
    _store_fixture_extraction(resource["resource_id"], owner_id)

    opened = client.post("/chat/conversations/blank")
    assert opened.status_code == 200
    conversation_id = opened.json()["conversation_id"]
    attached = client.post(
        f"/chat/conversations/{conversation_id}/resources",
        json={"resource_ids": [resource["resource_id"]]},
    )
    assert attached.status_code == 200
    assert [row["resource_id"] for row in attached.json()] == [resource["resource_id"]]

    received = {}

    def local_model_stub(history, content, documents):
        received.update(history=history, content=content, documents=documents)
        return "The print date is 15-07-2026 (application.pdf, page 1)."

    monkeypatch.setattr(chat_api, "generate_chat_reply", local_model_stub)
    result = client.post(
        f"/chat/conversations/{conversation_id}/messages",
        json={"content": "Summarize the attached PDF and cite its page."},
    )
    assert result.status_code == 200
    assert [message["role"] for message in result.json()["messages"]] == ["user", "assistant"]
    assert received["documents"][0]["data"]["text"] == "The application print date is 15-07-2026."
    assert received["content"] == "Summarize the attached PDF and cite its page."

    detached = client.delete(
        f"/chat/conversations/{conversation_id}/resources/{resource['resource_id']}"
    )
    assert detached.status_code == 204
    assert client.get(f"/chat/conversations/{conversation_id}/resources").json() == []
    # The × detaches the file from this chat; it does not erase the private upload.
    assert client.get(f"/resources/{resource['resource_id']}").status_code == 200
    assert client.get(f"/resources/{resource['resource_id']}/content").content == original


def test_other_account_cannot_read_or_attach_chat_documents(signed_chat):
    client, _owner_id, _email, _password = signed_chat
    resource, _original = _upload_pdf(client)
    conversation = client.post("/chat/conversations/blank").json()
    conversation_id = conversation["conversation_id"]

    assert client.post("/auth/logout").status_code == 200
    stranger = client.post("/auth/register", json={
        "full_name": "Other Account", "email": "other@example.test", "password": "safe-pass456",
    })
    assert stranger.status_code == 200
    assert client.get(f"/chat/conversations/{conversation_id}").status_code == 404
    assert client.get(f"/chat/conversations/{conversation_id}/resources").status_code == 404
    assert client.post(
        f"/chat/conversations/{conversation_id}/resources",
        json={"resource_ids": [resource["resource_id"]]},
    ).status_code == 404
    assert client.get(f"/resources/{resource['resource_id']}/extraction").status_code == 404


@pytest.mark.parametrize(("failure", "status", "expected_detail"), [
    (GeminiGenerationError("Gemini was unavailable. Try again later."), 503,
     "Gemini was unavailable. Try again later."),
    (TimeoutError("Gemini request timed out"), 504,
     "The assistant took too long to respond. Try again."),
])
def test_provider_failure_does_not_save_a_half_turn(
    signed_chat, monkeypatch, failure, status, expected_detail,
):
    client, owner_id, _email, _password = signed_chat
    conversation = client.post("/chat/conversations/blank").json()

    def unavailable(*_args, **_kwargs):
        raise failure

    monkeypatch.setattr(chat_api, "generate_chat_reply", unavailable)
    response = client.post(
        f"/chat/conversations/{conversation['conversation_id']}/messages",
        json={"content": "What is today's date?"},
    )
    assert response.status_code == status
    assert response.json()["detail"] == expected_detail
    saved = db.get_conversation(conversation["conversation_id"], owner_id)
    assert saved["messages"] == []


def test_rate_limit_error_is_sanitized_before_it_reaches_chat_ui(monkeypatch):
    monkeypatch.setattr(chat_agent, "get_settings", lambda: SimpleNamespace(
        gemini_api_key="test-key", model_name="test-model", app_timezone="Asia/Kolkata",
    ))

    class RateLimitedModel:
        def __init__(self, **_kwargs):
            pass

        def invoke(self, _messages):
            raise GoogleRateLimitError("secret provider payload")

    monkeypatch.setattr(langchain_google_genai, "ChatGoogleGenerativeAI", RateLimitedModel)
    with pytest.raises(GeminiGenerationError, match="rate or quota limit") as error:
        chat_agent.generate_chat_reply([], "Hi")
    assert "secret provider payload" not in str(error.value)


def test_chat_prompt_uses_local_today_instead_of_a_pdf_print_date(monkeypatch):
    captured = {}
    monkeypatch.setattr(chat_agent, "get_settings", lambda: SimpleNamespace(
        gemini_api_key="test-key", model_name="test-model", app_timezone="Asia/Kolkata",
    ))

    class FrozenDateTime:
        @staticmethod
        def now(tz=None):
            # 00:30 in India on December 18, while still December 17 UTC.
            return RealDateTime(2026, 12, 17, 19, 0, tzinfo=timezone.utc).astimezone(tz)

    class Model:
        def __init__(self, **_kwargs):
            pass

        def invoke(self, messages):
            captured["messages"] = messages
            return SimpleNamespace(content="Today is December 18, 2026.")

    monkeypatch.setattr(chat_agent, "datetime", FrozenDateTime)
    monkeypatch.setattr(langchain_google_genai, "ChatGoogleGenerativeAI", Model)
    documents = [{
        "resource_id": "fixture-id",
        "original_filename": "application.pdf",
        "mime_type": "application/pdf",
        "processing_status": "processed",
        "data": {
            "text": "The application print date is 15-07-2026.",
            "document": {"texts": [{
                "text": "The application print date is 15-07-2026.",
                "prov": [{"page_no": 1}],
            }]},
        },
    }]

    answer = chat_agent.generate_chat_reply([], "What is today's date?", documents)
    system_prompt = captured["messages"][0].content
    user_prompt = captured["messages"][-1].content
    assert answer == "Today is December 18, 2026."
    assert "Current date: 2026-12-18 (Asia/Kolkata)" in system_prompt
    assert "do not substitute a date printed in an attached document" in system_prompt
    assert "15-07-2026" in user_prompt


def test_invalid_app_timezone_fails_with_a_safe_configuration_error(monkeypatch):
    monkeypatch.setenv("APP_TIMEZONE", "Not/A_Timezone")
    get_settings.cache_clear()
    try:
        with pytest.raises(ValueError, match="APP_TIMEZONE must be a valid IANA timezone"):
            get_settings()
    finally:
        get_settings.cache_clear()


