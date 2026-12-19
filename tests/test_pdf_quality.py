"""PDF-quality unit tests use deterministic ReportLab-generated fixtures."""
from __future__ import annotations

import io
import importlib.util

import pytest
from pypdf import PdfReader
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from document_generation.compilation import (
    CompilationIssue,
    CompilationResult,
    CompilationWarning,
    PDFPageInfo,
    PDFQualityValidator,
    PDFTextSpan,
    PDFValidationConfig,
)
from document_generation.schema import PageMargins


def reportlab_fixture_pdf() -> bytes:
    """A two-page fixture: known text, a margin intrusion, then an intentional blank page."""
    buffer = io.BytesIO()
    page = canvas.Canvas(buffer, pagesize=letter)
    page.setTitle("PDF quality fixture")
    page.setFont("Helvetica", 16)
    page.drawString(72, 730, "Fixture Research Title")
    page.setFont("Helvetica", 11)
    page.drawString(72, 700, "Expected fixture sentence.")
    page.drawString(3, 500, "Text near the trim edge.")
    page.showPage()
    page.showPage()
    page.save()
    return buffer.getvalue()


def compilation_result(pdf: bytes | None, **overrides) -> CompilationResult:
    values = {
        "compilation_id": "pdf-quality-fixture",
        "status": "succeeded",
        "backend": "pdflatex",
        "artifact_bytes": pdf,
        "duration_ms": 10,
        "output_file_size_bytes": len(pdf) if pdf else None,
        "page_count": 2 if pdf else None,
        "template_id": "general-research-paper",
        "template_version": "1.0",
    }
    values.update(overrides)
    return CompilationResult(**values)


def test_empty_invalid_pdf_and_pdf_size_limit_are_reported_without_parser():
    validator = PDFQualityValidator()
    empty_report = validator.validate(compilation_result(None))
    assert empty_report.status == "failed"
    assert empty_report.issues[0].issue_type == "invalid_pdf"

    bad_report = validator.validate(compilation_result(b"not pdf"))
    assert bad_report.status == "failed"
    assert bad_report.issues[0].issue_type == "invalid_pdf"

    too_large = b"%PDF-" + b"x" * 1024
    limited = PDFQualityValidator(PDFValidationConfig(max_pdf_bytes=1024))
    report = limited.validate(compilation_result(too_large))
    assert report.status == "failed"
    assert report.issues[0].issue_type == "resource_limit"


def test_fixture_is_a_real_two_page_pdf_with_known_text_and_intentional_blank():
    reader = PdfReader(io.BytesIO(reportlab_fixture_pdf()))
    assert len(reader.pages) == 2
    assert "Fixture Research Title" in reader.pages[0].extract_text()
    assert "Expected fixture sentence." in reader.pages[0].extract_text()
    assert not reader.pages[1].extract_text().strip()


def test_compiler_citation_and_overflow_diagnostics_are_preserved():
    result = compilation_result(
        None,
        status="failed",
        errors=(CompilationIssue(category="unresolved_reference", message="Unresolved citation."),),
        warnings=(CompilationWarning(code="overfull_box", message="Overfull hbox on page 1."),),
    )
    report = PDFQualityValidator().validate(result)
    assert report.status == "failed"
    assert {issue.issue_type for issue in report.issues} >= {
        "invalid_pdf", "unresolved_reference", "latex_overflow",
    }


def test_valid_fixture_exposes_dependency_blocker_when_pymupdf_is_missing():
    if importlib.util.find_spec("pymupdf") is not None:
        pytest.skip("PyMuPDF is installed; real rendering assertions are in the integration test.")
    report = PDFQualityValidator().validate(compilation_result(reportlab_fixture_pdf()))
    assert report.status == "failed"
    assert report.issues[-1].issue_type == "dependency_unavailable"


def test_reportlab_fixture_renders_inspects_and_checks_quality():
    pymupdf = pytest.importorskip("pymupdf", reason="Install requirements.txt for PyMuPDF fixture integration tests.")
    del pymupdf
    pdf = reportlab_fixture_pdf()
    result = compilation_result(pdf)
    validator = PDFQualityValidator()

    rendered = validator.render_page(result, 1, dpi=72)
    assert rendered.png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    assert rendered.width_pixels == round(letter[0])
    assert rendered.height_pixels == round(letter[1])

    page_range = list(validator.render_pages(result, page_range=(2, 2), dpi=72))
    assert [page.page_number for page in page_range] == [2]

    inspection = validator.inspect(result, pages=(1,))
    assert inspection.total_pages == 2
    page = inspection.pages[0]
    assert page.width_pt == letter[0] and page.height_pt == letter[1]
    assert "Expected fixture sentence." in page.text
    assert page.text_spans and page.text_spans[0].bbox[0] >= 0
    assert page.fonts and any("Helvetica" in item.name for item in page.fonts)

    report = validator.validate(
        result,
        expected_content=("Expected fixture sentence.", "This phrase is absent."),
    )
    assert report.status == "warning"
    assert {issue.issue_type for issue in report.issues} >= {
        "margin_violation", "unexpected_blank_page", "missing_expected_content",
    }
    assert report.total_pages == 2 and report.pages_checked == 2


def test_page_selection_and_render_limits():
    pymupdf = pytest.importorskip("pymupdf", reason="Install requirements.txt for PyMuPDF fixture integration tests.")
    del pymupdf
    result = compilation_result(reportlab_fixture_pdf())
    with pytest.raises(ValueError, match="one-based"):
        PDFQualityValidator().render_page(result, 0)
    limited = PDFQualityValidator(PDFValidationConfig(max_render_pixels=100_000))
    with pytest.raises(ValueError, match="pixel limit"):
        limited.render_page(result, 1, dpi=144)


def test_validation_config_rejects_default_dpi_above_cap():
    with pytest.raises(ValueError, match="default_dpi"):
        PDFValidationConfig(default_dpi=300, max_dpi=144)


def test_layout_heuristics_flag_trim_intrusion_but_skip_ieee_overlap_assumptions():
    validator = PDFQualityValidator()
    first = PDFTextSpan(text="Heading", bbox=(3, 100, 80, 116), font="Helvetica",
                        font_size_pt=12, block_index=0, line_index=0, span_index=0)
    second = PDFTextSpan(text="Different overprint", bbox=(3, 100, 80, 116), font="Helvetica",
                         font_size_pt=12, block_index=1, line_index=0, span_index=0)
    page = PDFPageInfo(
        page_number=1, width_pt=612, height_pt=792, rotation=0,
        text="Heading Different overprint", text_spans=(first, second), fonts=(),
        has_images=False, has_drawings=False, has_annotations=False,
    )
    issues = validator._layout_issues(page, PageMargins(), "general-research-paper")
    assert {issue.issue_type for issue in issues} >= {"margin_violation", "possible_text_overlap"}
    assert not validator._layout_issues(page, None, "ieee-conference")


def test_page_range_resolves_to_zero_based_indices_and_rejects_invalid_selection():
    validator = PDFQualityValidator()
    assert validator._select_pages(6, None, (2, 4)) == (1, 2, 3)
    assert validator._select_pages(6, (1, 6), None) == (0, 5)
    with pytest.raises(ValueError, match="one-based"):
        validator._select_pages(6, (0,), None)
