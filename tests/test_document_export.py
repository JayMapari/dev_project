"""MVP research-to-PDF export integration using real PDF fixtures and modules."""
from __future__ import annotations

import base64
import html
import io
import json

import pytest
from fastapi import HTTPException
from reportlab.lib.pagesizes import A4, letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from api import document_export
from api.document_export import DocumentExportError, DocumentExportResult, generate_document_pdf
from api.main import DocumentExportRequest, create_app
from document_generation import (
    AppendixPlan, AppendixSubsection, ContentBlockMapping, DocumentPlan, OutlineSection,
)
from document_generation.compilation import CompilationResult, PDFQualityValidator, ValidationReport
from document_generation.planning import DocumentPlanningAgent
from database import db


TEMPLATES = [
    "general-research-paper", "ieee-conference", "technical-report", "literature-review",
]
def saved_session():
    return {
        "research_id": "doc-export-session",
        "query": "How does urban tree cover affect heat exposure?",
        "status": "completed",
        "payload": {
            "output_format": "report",
            "research_findings": [{
                "title": "Urban canopy and heat exposure",
                "url": "https://example.org/canopy",
                "content": "The study reports lower surface temperatures under canopy.",
                "published_date": "2024",
            }],
            "final_report": {
                "title": "Urban Canopy and Heat Exposure",
                "abstract": "This review summarizes evidence about urban tree cover and heat exposure [1].",
                "sections": [
                    {"title": "Introduction", "content": "Urban heat exposure varies with tree cover [1]."},
                    {"title": "Findings", "content": "The cited study reports lower surface temperatures under canopy [1]."},
                    {"title": "Conclusion", "content": "The result is limited to the reported study context [1]."},
                ],
                "references": [{
                    "title": "Urban canopy and heat exposure",
                    "author": "A. Researcher",
                    "publisher": "Example Journal",
                    "published_date": "2024",
                    "url": "https://example.org/canopy",
                }],
            },
        },
    }


def real_pdf_fixture(session, template_id):
    report = session["payload"]["final_report"]
    text = [report["title"], report["abstract"], "References"]
    text.extend(reference["title"] for reference in report["references"])
    for section in report["sections"]:
        text.extend((section["title"], section["content"]))
    page_size = letter if template_id == "ieee-conference" else A4
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=page_size, leftMargin=72, rightMargin=72,
                            topMargin=72, bottomMargin=72)
    styles = getSampleStyleSheet()
    story = []
    for item in text:
        story.extend((Paragraph(html.escape(item), styles["BodyText"]), Spacer(1, 6)))
    doc.build(story)
    return buffer.getvalue()


class FakePlanner:
    def plan(self, document, *, skill_id, skill_instructions, template_metadata, user_requirements):
        records, main_sections, appendix_sections, appendices, *_ = DocumentPlanningAgent()._inventory(document)
        return DocumentPlan(
            document_id=document.metadata.document_id,
            selected_skill_id=skill_id,
            selected_template_id=template_metadata.template_id,
            objective="Format the saved research question as a source-based document.",
            target_audience="Readers of academic research.",
            outline=[OutlineSection(
                outline_id=item["section_id"], existing_section_id=item["section_id"],
                title=item["title"], order=item["order"], parent_outline_id=item["parent_section_id"],
            ) for item in main_sections],
            content_block_mappings=[ContentBlockMapping(
                block_id=record.block_id, source_location=record.source_location,
            ) for record in records],
            appendix_organization=[AppendixPlan(
                appendix_id=appendix["appendix_id"], order=appendix["order"],
                subsections=[AppendixSubsection(
                    section_id=item["section_id"], title=item["title"], order=item["order"],
                    parent_section_id=item["parent_section_id"],
                ) for item in appendix_sections[appendix["appendix_id"]]],
            ) for appendix in appendices],
        )


class FakeCompiler:
    service_url = "http://compiler.internal"

    def __init__(self, session):
        self.session = session

    def compile_document(self, rendered):
        pdf = real_pdf_fixture(self.session, rendered.template_id)
        return CompilationResult(
            compilation_id="document-export-fixture", status="succeeded", backend="pdflatex",
            artifact_bytes=pdf, duration_ms=15, output_file_size_bytes=len(pdf), page_count=1,
            template_id=rendered.template_id, template_version=rendered.template_version,
        )


class HealthResponse:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    @staticmethod
    def read(_limit=4096):
        return b'{"status":"ready"}'


@pytest.mark.parametrize("template_id", TEMPLATES)
def test_full_document_pipeline_renders_and_validates_a_real_pdf(monkeypatch, template_id):
    session = saved_session()
    monkeypatch.setenv("DOCUMENT_COMPILER_URL", "http://compiler.internal")
    monkeypatch.setattr(document_export.urllib.request, "urlopen", lambda *_args, **_kwargs: HealthResponse())
    result = generate_document_pdf(
        session, template_id, planner=FakePlanner(), compiler=FakeCompiler(session),
        validator=PDFQualityValidator(),
    )
    assert result.pdf.startswith(b"%PDF-")
    assert result.filename == "Urban-Canopy-and-Heat-Exposure"
    assert result.validation.status in {"passed", "warning"}
    assert result.validation.total_pages == 1
    assert result.validation.pages_checked == 1
    assert not any(issue.severity == "error" for issue in result.validation.issues)


def test_unavailable_compiler_stops_before_document_planning(monkeypatch):
    monkeypatch.setenv("DOCUMENT_COMPILER_URL", "http://compiler.internal")
    def unavailable(*_args, **_kwargs):
        raise OSError("private internal detail")
    monkeypatch.setattr(document_export.urllib.request, "urlopen", unavailable)
    with pytest.raises(DocumentExportError) as exc:
        generate_document_pdf(saved_session(), "general-research-paper", planner=object())
    assert exc.value.status_code == 503
    assert "private internal detail" not in str(exc.value)


def _call_without_event_loop(coroutine):
    try:
        coroutine.send(None)
    except StopIteration as completed:
        return completed.value
    raise AssertionError("The route unexpectedly yielded while running its immediate mocked work")


def _export_endpoint(app):
    return next(route.endpoint for route in app.routes
                if getattr(route, "path", None) == "/research/{research_id}/document/pdf")


def test_authenticated_export_route_returns_pdf_and_bounded_validation_header(monkeypatch):
    session = saved_session()
    report = ValidationReport(status="warning", compilation_id="export-test", total_pages=1,
        pages_checked=1, issues=())
    monkeypatch.setattr(db, "get_session", lambda research_id, owner: session if (research_id, owner) == ("doc-export-session", "owner-1") else None)
    monkeypatch.setattr("api.main.generate_document_pdf", lambda *_args: DocumentExportResult(
        real_pdf_fixture(session, "general-research-paper"), "Urban-Canopy", report,
    ))
    async def immediate(function, *args):
        return function(*args)
    monkeypatch.setattr("api.main.run_in_threadpool", immediate)
    app = create_app()
    response = _call_without_event_loop(_export_endpoint(app)(
        "doc-export-session", DocumentExportRequest(template_id="general-research-paper"),
        {"user_id": "owner-1"},
    ))
    assert response.status_code == 200
    assert response.media_type == "application/pdf"
    assert response.headers["content-disposition"].startswith("inline;")
    decoded = json.loads(base64.urlsafe_b64decode(response.headers["x-document-validation"]))
    assert decoded["status"] == "warning"
    assert response.body.startswith(b"%PDF-")


def test_authenticated_export_hides_non_owned_research_session(monkeypatch):
    monkeypatch.setattr(db, "get_session", lambda research_id, owner: None)
    app = create_app()
    endpoint = _export_endpoint(app)
    with pytest.raises(HTTPException) as exc:
        _call_without_event_loop(endpoint(
            "secret-session", DocumentExportRequest(template_id="general-research-paper"),
            {"user_id": "intruder"},
        ))
    assert exc.value.status_code == 404
