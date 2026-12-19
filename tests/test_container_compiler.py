"""Focused handoff and worker authentication tests for Module 06.1."""
from __future__ import annotations

import base64
import hashlib
import hmac
import importlib.util
import json
from pathlib import Path

import pytest
from pypdf import PdfWriter

from document_generation import Document, DocumentTemplateRenderer, TemplateRegistry
from document_generation.compilation import CompilationConfig, CompilationResult, ContainerPDFCompiler


TOKEN = "container-test-token-with-at-least-32-bytes"


def render_one():
    registry = TemplateRegistry()
    document = Document.model_validate({
        "metadata": {"document_id": "container-test", "title": "Container test", "document_type": "research_paper"},
        "content": {"sections": [{
            "section_id": "sec-introduction", "title": "Introduction",
            "content_blocks": [{"type": "paragraph", "text": "A compilation handoff test."}],
        }]},
    })
    return DocumentTemplateRenderer(registry).render(document, registry.get("general-research-paper"))


def one_page_pdf() -> bytes:
    import io
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    target = io.BytesIO()
    writer.write(target)
    return target.getvalue()


def load_worker_module():
    path = Path(__file__).parents[1] / "docker" / "document-compiler" / "service.py"
    spec = importlib.util.spec_from_file_location("document_compiler_worker_test", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_container_client_rejects_tampering_before_network():
    from dataclasses import replace
    rendered = render_one()
    client = ContainerPDFCompiler("http://compiler.invalid", TOKEN)
    result = client.compile_document(replace(rendered, latex=rendered.latex + r"\input{secret}"))
    assert result.status == "failed"
    assert result.errors[0].category == "invalid_source"


def test_container_client_authenticates_request_and_response(monkeypatch):
    captured = {}
    pdf = one_page_pdf()
    rendered = render_one()
    result_payload = CompilationResult(
        compilation_id="container-test-result", status="succeeded", backend="pdflatex",
        artifact_bytes=pdf, duration_ms=25, output_file_size_bytes=len(pdf), page_count=1,
        template_id=rendered.template_id, template_version=rendered.template_version,
    )
    response_body = json.dumps(
        {**result_payload.model_dump(mode="json", exclude={"artifact_bytes"}),
         "artifact_base64": base64.b64encode(pdf).decode("ascii")},
        separators=(",", ":"), sort_keys=True,
    ).encode()
    response_signature = hmac.new(TOKEN.encode(), response_body, hashlib.sha256).hexdigest()

    class Response:
        headers = {"X-Compiler-Response-Signature": response_signature}

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self, _limit=-1):
            return response_body

    def fake_urlopen(request, timeout):
        body = request.data
        captured["authorization"] = request.get_header("Authorization")
        captured["request_signature_valid"] = hmac.compare_digest(
            request.get_header("X-compiler-request-signature"),
            hmac.new(TOKEN.encode(), body, hashlib.sha256).hexdigest(),
        )
        captured["request"] = json.loads(body)
        return Response()

    monkeypatch.setattr("document_generation.compilation.remote.urllib.request.urlopen", fake_urlopen)
    client = ContainerPDFCompiler(
        "http://compiler.internal", TOKEN,
        config=CompilationConfig(backend="pdflatex", distribution="texlive"),
    )
    result = client.compile_document(rendered)
    assert captured["authorization"] == f"Bearer {TOKEN}"
    assert captured["request_signature_valid"]
    assert captured["request"]["rendered"]["source_integrity"] == rendered.source_integrity
    assert result.status == "succeeded" and result.artifact_bytes == pdf


def test_worker_authentication_rejects_bad_token_and_modified_body(monkeypatch):
    worker = load_worker_module()
    monkeypatch.setattr(worker, "TOKEN", TOKEN)
    body = b'{"rendered":{}}'
    valid_signature = hmac.new(TOKEN.encode(), body, hashlib.sha256).hexdigest()
    assert worker._authorized({
        "Authorization": f"Bearer {TOKEN}",
        "X-Compiler-Request-Signature": valid_signature,
    }, body)
    assert not worker._authorized({
        "Authorization": "Bearer wrong-token",
        "X-Compiler-Request-Signature": valid_signature,
    }, body)
    assert not worker._authorized({
        "Authorization": f"Bearer {TOKEN}",
        "X-Compiler-Request-Signature": valid_signature,
    }, body + b"tampered")


def test_worker_refuses_missing_or_short_shared_secret(monkeypatch):
    worker = load_worker_module()
    monkeypatch.setattr(worker, "TOKEN", "")
    assert not worker._token_ok()
    assert not worker._authorized({}, b"{}")
    monkeypatch.setattr(worker, "TOKEN", "too-short")
    assert not worker._token_ok()
