"""Small integration layer for compiling a saved research result as a PDF."""
from __future__ import annotations

import base64
import importlib.util
import json
import logging
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from document_generation.adapter import research_output_to_document
from document_generation.compilation import (
    CompilationConfig,
    ContainerPDFCompiler,
    PDFQualityValidator,
    ValidationReport,
)
from document_generation.planning import DocumentPlanningAgent
from document_generation.schema import Document
from document_generation.skills.registry import SkillRegistry
from document_generation.templates import DocumentTemplateRenderer, TemplateRegistry

logger = logging.getLogger(__name__)


class DocumentExportError(RuntimeError):
    """An expected, user-safe document generation failure."""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class DocumentExportResult:
    pdf: bytes
    filename: str
    validation: ValidationReport


def _check_compiler_ready(compiler: ContainerPDFCompiler) -> None:
    """Check the configured private worker before spending tokens on a document plan."""
    try:
        request = urllib.request.Request(f"{compiler.service_url}/health", method="GET")
        with urllib.request.urlopen(request, timeout=4) as response:
            status = json.loads(response.read(4096).decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError):
        raise DocumentExportError(503, "The document compiler is unavailable. Start the document compiler service and retry.") from None
    if not isinstance(status, dict) or status.get("status") != "ready":
        raise DocumentExportError(503, "The document compiler is not ready. Check its health and retry.")


def _filename(title: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", title).strip("-_")[:80] or "research-document"


def generate_document_pdf(
    session: dict,
    template_id: str,
    *,
    planner: DocumentPlanningAgent | None = None,
    compiler: ContainerPDFCompiler | None = None,
    validator: PDFQualityValidator | None = None,
) -> DocumentExportResult:
    """Run the existing document modules over an already-saved research result.

    Hosted generation deliberately has no local compiler fallback. The caller
    supplies the authenticated research session after checking ownership.
    """
    payload = session.get("payload") or {}
    if session.get("status") != "completed":
        raise DocumentExportError(409, "Document export is available after research has completed.")
    if not (payload.get("final_report") or payload.get("final_paper")):
        raise DocumentExportError(409, "This research session does not contain a completed report.")

    service_url = os.environ.get("DOCUMENT_COMPILER_URL", "").strip()
    if not service_url:
        raise DocumentExportError(503, "The isolated document compiler is not configured on this host.")

    try:
        template_registry = TemplateRegistry()
        template = template_registry.get(template_id)
    except (ValueError, KeyError):
        raise DocumentExportError(422, "Select one of the supported document templates.") from None

    # Construct only from the owner's saved report and source records. The
    # selected template supplies the compatible schema type, skill and layout.
    source = dict(payload)
    source["user_query"] = session.get("query", "")
    source["topic"] = session.get("query", "")
    try:
        document = research_output_to_document(source)
        document = document.model_copy(update={
            "metadata": document.metadata.model_copy(update={
                "document_type": template.compatible_document_types[0],
            }),
            "formatting": template.formatting.as_document_formatting(template.template_id),
        })
        skill_id = template.compatible_skill_ids[0]
        skills = SkillRegistry(Path(__file__).resolve().parents[1] / "document_generation" / "skills" / "definitions")
        skills.discover()
        instructions = skills.load_skill_instructions(skill_id)
    except Exception as exc:
        logger.warning("document_export_input_failed error_type=%s", type(exc).__name__)
        raise DocumentExportError(422, "The saved research result could not be prepared for this template.") from None

    if planner is None:
        from config.settings import get_settings
        if not get_settings().gemini_api_key.strip():
            raise DocumentExportError(503, "Document planning requires Gemini. Configure the provider and retry.")
        planner = DocumentPlanningAgent()
    if compiler is None:
        try:
            compiler = ContainerPDFCompiler(
                service_url,
                config=CompilationConfig(backend="pdflatex", distribution="texlive"),
                request_timeout_seconds=180,
            )
        except (TypeError, ValueError):
            raise DocumentExportError(503, "The isolated document compiler configuration is invalid.") from None
    _check_compiler_ready(compiler)
    try:
        if importlib.util.find_spec("pymupdf") is None:
            raise ImportError("PyMuPDF not installed")
    except (ImportError, ValueError):
        raise DocumentExportError(503, "PDF quality validation is unavailable on this host.") from None

    try:
        plan = planner.plan(
            document,
            skill_id=skill_id,
            skill_instructions=instructions,
            template_metadata=template,
            user_requirements={
                "objective": session.get("query", "Prepare a clear document from the saved research."),
                "preserve_source_content": True,
            },
        )
    except Exception as exc:
        from document_generation.planning import DocumentPlanningTimeoutError, DocumentPlanningProviderError
        logger.warning("document_export_planning_failed error_type=%s", type(exc).__name__)
        if isinstance(exc, DocumentPlanningTimeoutError) or isinstance(exc, TimeoutError):
            raise DocumentExportError(504, "Document planning timed out. Retry the PDF generation.") from None
        if isinstance(exc, DocumentPlanningProviderError):
            raise DocumentExportError(503, "The document planning provider is unavailable. Retry later.") from None
        raise DocumentExportError(422, "The research result could not be planned for this template.") from None

    try:
        rendered = DocumentTemplateRenderer(template_registry).render(
            document, template, plan=plan, skill_id=skill_id,
        )
    except Exception as exc:
        logger.warning("document_export_render_failed error_type=%s", type(exc).__name__)
        raise DocumentExportError(422, "The document could not be rendered with the selected template.") from None

    try:
        result = compiler.compile_document(rendered)
    except TimeoutError:
        raise DocumentExportError(504, "PDF compilation timed out. Retry the export.") from None
    except Exception as exc:
        logger.warning("document_export_compile_failed error_type=%s", type(exc).__name__)
        raise DocumentExportError(503, "The isolated document compiler could not complete this export.") from None
    if result.status != "succeeded" or not result.artifact_bytes:
        category = result.errors[0].category if result.errors else "compiler_error"
        logger.warning("document_export_compile_failed category=%s", category)
        if category == "timeout":
            raise DocumentExportError(504, "PDF compilation timed out. Retry the export.")
        if category == "resource_limit":
            raise DocumentExportError(503, "The document compiler is at capacity. Retry the export shortly.")
        if category in {"compiler_unavailable", "missing_package", "subprocess_error"}:
            raise DocumentExportError(503, "The document compiler could not complete this export. Check compiler health.")
        raise DocumentExportError(422, "PDF compilation failed for this document. Review the report content and retry.")

    try:
        report = (validator or PDFQualityValidator()).validate(result, document=document)
    except Exception as exc:
        logger.warning("document_export_validation_failed error_type=%s", type(exc).__name__)
        raise DocumentExportError(503, "PDF quality validation could not complete on this host.") from None
    if report.status == "failed":
        if any(issue.issue_type == "dependency_unavailable" for issue in report.issues):
            raise DocumentExportError(503, "PDF quality validation is unavailable on this host.")
        raise DocumentExportError(422, "The generated PDF did not pass document quality validation.")
    return DocumentExportResult(
        pdf=result.artifact_bytes,
        filename=_filename(document.metadata.title),
        validation=report,
    )


def validation_header(report: ValidationReport) -> str:
    """Return a bounded validation summary for the PDF download response."""
    visible = report.issues[:5]
    summary = {
        "status": report.status,
        "total_pages": report.total_pages,
        "total_issues": len(report.issues),
        "truncated": len(report.issues) > len(visible),
        "issues": [
            {
                "page_number": issue.page_number,
                "issue_type": issue.issue_type,
                "severity": issue.severity,
                "description": issue.description[:220],
                "suggested_correction": issue.suggested_correction[:160],
            }
            for issue in visible
        ],
    }
    return base64.urlsafe_b64encode(json.dumps(summary, separators=(",", ":")).encode("utf-8")).decode("ascii")
