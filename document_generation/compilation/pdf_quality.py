"""Bounded PDF inspection, page rendering, and deterministic quality checks."""
from __future__ import annotations

import contextlib
import math
import re
import unicodedata
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from document_generation.compilation.compiler import CompilationResult
from document_generation.schema import (
    Document,
    FigureBlock,
    ListBlock,
    PageMargins,
    ParagraphBlock,
    Section,
    TableBlock,
)
from document_generation.templates.registry import TemplateRegistry, TemplateRegistryError


ValidationStatus = Literal["passed", "warning", "failed"]
ValidationSeverity = Literal["error", "warning", "info"]
ValidationIssueType = Literal[
    "invalid_pdf", "resource_limit", "dependency_unavailable", "text_outside_page",
    "margin_violation", "possible_text_overlap", "missing_expected_content",
    "unexpected_blank_page", "unresolved_reference", "latex_overflow", "compiler_error",
    "page_count_mismatch",
]
BoundingBox = tuple[float, float, float, float]


class PDFValidationError(ValueError):
    """The PDF cannot be safely inspected or rendered with the configured limits."""


class PDFValidationConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    max_pdf_bytes: int = Field(default=30_000_000, strict=True, ge=1024, le=200_000_000)
    max_pages: int = Field(default=500, strict=True, ge=1, le=5000)
    default_dpi: int = Field(default=144, strict=True, ge=36, le=600)
    max_dpi: int = Field(default=300, strict=True, ge=36, le=600)
    max_render_pixels: int = Field(default=12_000_000, strict=True, ge=100_000, le=100_000_000)
    max_png_bytes: int = Field(default=30_000_000, strict=True, ge=1024, le=100_000_000)
    max_text_chars: int = Field(default=2_000_000, strict=True, ge=1024, le=20_000_000)
    max_spans_per_page: int = Field(default=20_000, strict=True, ge=100, le=100_000)
    max_spans_total: int = Field(default=50_000, strict=True, ge=100, le=500_000)
    max_overlap_checks_per_page: int = Field(default=30_000, strict=True, ge=100, le=500_000)
    page_edge_tolerance_pt: float = Field(default=2.0, strict=True, ge=0, le=24)
    margin_tolerance_pt: float = Field(default=8.0, strict=True, ge=0, le=72)
    max_expected_items: int = Field(default=500, strict=True, ge=1, le=5000)

    @model_validator(mode="after")
    def default_dpi_fits_limit(self) -> "PDFValidationConfig":
        if self.default_dpi > self.max_dpi:
            raise ValueError("default_dpi cannot exceed max_dpi")
        return self


class ValidationIssue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    page_number: int | None = Field(default=None, strict=True, ge=1)
    issue_type: ValidationIssueType
    severity: ValidationSeverity
    description: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=500)]
    suggested_correction: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=500)]


class ValidationReport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    status: ValidationStatus
    compilation_id: str
    total_pages: int = Field(default=0, ge=0)
    pages_checked: int = Field(default=0, ge=0)
    issues: tuple[ValidationIssue, ...] = ()


class PDFTextSpan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    text: Annotated[str, StringConstraints(strict=True, max_length=100_000)]
    bbox: BoundingBox
    font: str = ""
    font_size_pt: float = Field(default=0, ge=0)
    block_index: int = Field(ge=0)
    line_index: int = Field(ge=0)
    span_index: int = Field(ge=0)


class PDFFontInfo(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    xref: int = Field(ge=0)
    name: str = ""
    resource_name: str = ""
    extension: str = ""
    font_type: str = ""
    encoding: str = ""


class PDFPageInfo(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    page_number: int = Field(ge=1)
    width_pt: float = Field(gt=0)
    height_pt: float = Field(gt=0)
    rotation: int = Field(ge=0, le=359)
    text: str
    text_spans: tuple[PDFTextSpan, ...]
    fonts: tuple[PDFFontInfo, ...]
    has_images: bool
    has_drawings: bool
    has_annotations: bool


class PDFInspection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    compilation_id: str
    total_pages: int = Field(ge=1)
    pages: tuple[PDFPageInfo, ...]


class RenderedPDFPage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    page_number: int = Field(ge=1)
    width_pixels: int = Field(gt=0)
    height_pixels: int = Field(gt=0)
    dpi: int = Field(ge=36, le=600)
    png_bytes: bytes


@dataclass(frozen=True)
class _SpanBox:
    span: PDFTextSpan


def _pymupdf():
    try:
        import pymupdf
    except ImportError as exc:
        raise PDFValidationError("PyMuPDF is unavailable; install the pinned project dependency.") from exc
    return pymupdf


def _normalize_text(value: str) -> str:
    text = unicodedata.normalize("NFKC", value).casefold().replace("\u00ad", "")
    text = re.sub(r"(?<=\w)[\-\u2010\u2011]\s*\n\s*(?=\w)", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _document_text_anchors(document: Document) -> list[str]:
    anchors = [document.metadata.title]
    if document.metadata.subtitle:
        anchors.append(document.metadata.subtitle)
    anchors.extend(item.text for item in document.content.abstract)
    anchors.extend(reference.title for reference in document.content.references if reference.title)

    def add_section(section: Section) -> None:
        anchors.append(section.title)
        for block in section.content_blocks:
            if isinstance(block, ParagraphBlock):
                anchors.append(block.text)
            elif isinstance(block, ListBlock):
                anchors.extend(item.text for item in block.items)
            elif isinstance(block, (FigureBlock, TableBlock)) and block.caption:
                anchors.append(block.caption)
        for subsection in section.subsections:
            add_section(subsection)

    for section in document.content.sections:
        add_section(section)
    for appendix in document.content.appendices:
        anchors.append(appendix.title)
        for block in appendix.content_blocks:
            if isinstance(block, ParagraphBlock):
                anchors.append(block.text)
            elif isinstance(block, ListBlock):
                anchors.extend(item.text for item in block.items)
        for section in appendix.subsections:
            add_section(section)
    return [item for item in anchors if item.strip()]


class PDFQualityValidator:
    """Read-only PDF rendering, inspection, and conservative quality validation."""

    def __init__(
        self,
        config: PDFValidationConfig | None = None,
        *,
        registry: TemplateRegistry | None = None,
    ) -> None:
        self.config = config or PDFValidationConfig()
        self.registry = registry or TemplateRegistry()

    def render_page(
        self,
        result: CompilationResult,
        page_number: int,
        *,
        dpi: int | None = None,
    ) -> RenderedPDFPage:
        return next(self.render_pages(result, pages=(page_number,), dpi=dpi))

    def render_pages(
        self,
        result: CompilationResult,
        *,
        pages: Sequence[int] | None = None,
        page_range: tuple[int, int] | None = None,
        dpi: int | None = None,
    ) -> Iterator[RenderedPDFPage]:
        """Yield one-based page renderings so callers can consume PNGs incrementally."""
        resolution = dpi if dpi is not None else self.config.default_dpi
        if type(resolution) is not int or not 36 <= resolution <= self.config.max_dpi:
            raise PDFValidationError(f"Rendering DPI must be between 36 and {self.config.max_dpi}.")
        pdf_bytes = self._artifact_bytes(result)
        with self._open_document(pdf_bytes) as doc:
            self._check_page_count(doc.page_count)
            page_indices = self._select_pages(doc.page_count, pages, page_range)
            pymupdf = _pymupdf()
            for page_index in page_indices:
                page = doc.load_page(page_index)
                width_pt, height_pt = float(page.rect.width), float(page.rect.height)
                width_px = math.ceil(width_pt * resolution / 72)
                height_px = math.ceil(height_pt * resolution / 72)
                if width_px * height_px > self.config.max_render_pixels:
                    raise PDFValidationError(
                        f"Page {page_index + 1} at {resolution} DPI exceeds the configured pixel limit."
                    )
                pixmap = page.get_pixmap(dpi=resolution, colorspace=pymupdf.csRGB, alpha=False)
                png = pixmap.tobytes("png")
                if len(png) > self.config.max_png_bytes:
                    raise PDFValidationError(f"Rendered page {page_index + 1} exceeds the configured PNG size limit.")
                yield RenderedPDFPage(
                    page_number=page_index + 1,
                    width_pixels=pixmap.width,
                    height_pixels=pixmap.height,
                    dpi=resolution,
                    png_bytes=png,
                )
                del pixmap, png

    def inspect(
        self,
        result: CompilationResult,
        *,
        pages: Sequence[int] | None = None,
        page_range: tuple[int, int] | None = None,
    ) -> PDFInspection:
        """Extract dimensions, text boxes, and font resources from selected pages."""
        pdf_bytes = self._artifact_bytes(result)
        with self._open_document(pdf_bytes) as doc:
            self._check_page_count(doc.page_count)
            indices = self._select_pages(doc.page_count, pages, page_range)
            inspected: list[PDFPageInfo] = []
            chars = 0
            spans_seen = 0
            for index in indices:
                info = self._inspect_page(doc, index)
                chars += len(info.text)
                spans_seen += len(info.text_spans)
                if chars > self.config.max_text_chars or spans_seen > self.config.max_spans_total:
                    raise PDFValidationError("PDF text extraction exceeds the configured inspection limits.")
                inspected.append(info)
            return PDFInspection(
                compilation_id=result.compilation_id,
                total_pages=doc.page_count,
                pages=tuple(inspected),
            )

    def validate(
        self,
        result: CompilationResult,
        *,
        document: Document | None = None,
        expected_content: Sequence[str] = (),
        expected_margins: PageMargins | None = None,
        allow_blank_pages: Sequence[int] = (),
    ) -> ValidationReport:
        """Run deterministic checks; layout findings are explicitly heuristic warnings."""
        issues = self._compiler_issues(result)
        data = result.artifact_bytes
        if not data:
            issues.append(self._issue(
                None, "invalid_pdf", "error", "CompilationResult contains no PDF bytes.",
                "Compile the document successfully and pass its artifact_bytes to validation.",
            ))
            return self._report(result, 0, 0, issues)
        if len(data) > self.config.max_pdf_bytes:
            issues.append(self._issue(
                None, "resource_limit", "error", "PDF exceeds the configured input size limit.",
                "Reduce the PDF size or raise max_pdf_bytes within the service memory budget.",
            ))
            return self._report(result, 0, 0, issues)
        if not data.startswith(b"%PDF-"):
            issues.append(self._issue(
                None, "invalid_pdf", "error", "PDF signature is missing or the file is empty.",
                "Regenerate the PDF and verify that the compiler returned a complete PDF artifact.",
            ))
            return self._report(result, 0, 0, issues)
        try:
            with self._open_document(data) as doc:
                page_count = doc.page_count
                if page_count <= 0:
                    issues.append(self._issue(
                        None, "invalid_pdf", "error", "PDF contains no pages.",
                        "Regenerate the document with at least one non-empty page.",
                    ))
                    return self._report(result, page_count, 0, issues)
                if page_count > self.config.max_pages:
                    issues.append(self._issue(
                        None, "resource_limit", "error", f"PDF has {page_count} pages; limit is {self.config.max_pages}.",
                        "Reduce the document page count or increase max_pages within the memory budget.",
                    ))
                    return self._report(result, page_count, 0, issues)
                if result.page_count is not None and result.page_count != page_count:
                    issues.append(self._issue(
                        None, "page_count_mismatch", "warning",
                        f"Compiler reported {result.page_count} pages; PyMuPDF reads {page_count}.",
                        "Check that the compilation artifact and its metadata came from the same compilation.",
                    ))
                margin_values = expected_margins or self._template_margins(result.template_id)
                normalized_pages: list[str] = []
                chars = 0
                span_count = 0
                pages_checked = 0
                allowed_blank = set(allow_blank_pages)
                for page_index in range(page_count):
                    info = self._inspect_page(doc, page_index)
                    chars += len(info.text)
                    span_count += len(info.text_spans)
                    if chars > self.config.max_text_chars or span_count > self.config.max_spans_total:
                        issues.append(self._issue(
                            page_index + 1, "resource_limit", "error",
                            "Text extraction reached a configured document limit; later pages were not checked.",
                            "Validate a smaller document or raise the relevant text or span limit within the memory budget.",
                        ))
                        normalized_pages = []
                        break
                    pages_checked += 1
                    normalized_pages.append(_normalize_text(info.text))
                    if not info.text.strip() and not info.has_images and not info.has_drawings and not info.has_annotations and page_index + 1 not in allowed_blank:
                        issues.append(self._issue(
                            page_index + 1, "unexpected_blank_page", "warning",
                            "Page has no extractable text, visible images, or vector drawings; it may be intentionally blank.",
                            "Check the rendered page and remove it only if it is unintended.",
                        ))
                    issues.extend(self._layout_issues(info, margin_values, result.template_id))
                if normalized_pages or not page_count:
                    extracted_text = " ".join(normalized_pages)
                    phrases = [*expected_content]
                    if document is not None:
                        phrases.extend(_document_text_anchors(document))
                    seen: set[str] = set()
                    for phrase in phrases[:self.config.max_expected_items]:
                        normalized = _normalize_text(str(phrase))
                        if len(normalized) < 3 or normalized in seen:
                            continue
                        seen.add(normalized)
                        if normalized not in extracted_text:
                            issues.append(self._issue(
                                None, "missing_expected_content", "warning",
                                f"Expected text was not found in the extracted PDF text: {str(phrase)[:180]!r}.",
                                "Check the page visually; text may be represented as an image, equation, or altered by font encoding.",
                            ))
                    if len(phrases) > self.config.max_expected_items:
                        issues.append(self._issue(
                            None, "resource_limit", "warning",
                            "Expected-content checking was capped at the configured item limit.",
                            "Pass only important text anchors or increase max_expected_items.",
                        ))
                return self._report(result, page_count, pages_checked, issues)
        except PDFValidationError as exc:
            if "PyMuPDF is unavailable" in str(exc):
                issue_type: ValidationIssueType = "dependency_unavailable"
            elif "configured" in str(exc) and "limit" in str(exc):
                issue_type: ValidationIssueType = "resource_limit"
            else:
                issue_type = "invalid_pdf"
            issues.append(self._issue(
                None, issue_type, "error", str(exc),
                "Install the pinned PyMuPDF dependency or provide a readable, unencrypted PDF artifact.",
            ))
            return self._report(result, 0, 0, issues)

    def _artifact_bytes(self, result: CompilationResult) -> bytes:
        if not isinstance(result, CompilationResult):
            raise PDFValidationError("Expected an existing Module 06 CompilationResult.")
        if not result.artifact_bytes:
            raise PDFValidationError("CompilationResult contains no PDF bytes.")
        if len(result.artifact_bytes) > self.config.max_pdf_bytes:
            raise PDFValidationError("PDF exceeds the configured input size limit.")
        if not result.artifact_bytes.startswith(b"%PDF-"):
            raise PDFValidationError("PDF signature is missing or the file is empty.")
        return result.artifact_bytes

    @contextlib.contextmanager
    def _open_document(self, data: bytes):
        pymupdf = _pymupdf()
        try:
            document = pymupdf.open(stream=data, filetype="pdf")
        except Exception as exc:
            raise PDFValidationError("PDF could not be opened or is corrupted.") from exc
        try:
            if document.is_encrypted:
                raise PDFValidationError("Encrypted PDFs are not inspected without a password.")
            yield document
        finally:
            document.close()

    def _check_page_count(self, count: int) -> None:
        if count < 1:
            raise PDFValidationError("PDF contains no pages.")
        if count > self.config.max_pages:
            raise PDFValidationError(f"PDF has {count} pages; limit is {self.config.max_pages}.")

    @staticmethod
    def _select_pages(
        page_count: int,
        pages: Sequence[int] | None,
        page_range: tuple[int, int] | None,
    ) -> tuple[int, ...]:
        if pages is not None and page_range is not None:
            raise PDFValidationError("Specify pages or page_range, not both.")
        if page_range is not None:
            if len(page_range) != 2:
                raise PDFValidationError("page_range must be an inclusive (start, end) pair.")
            start, end = page_range
            if start < 1 or end < start or end > page_count:
                raise PDFValidationError("page_range is outside the PDF page range.")
            return tuple(range(start - 1, end))
        selected = tuple(range(page_count)) if pages is None else tuple(pages)
        if not selected or len(set(selected)) != len(selected):
            raise PDFValidationError("Page selection must be non-empty and contain no duplicates.")
        if any(type(number) is not int or number < 1 or number > page_count for number in selected):
            raise PDFValidationError("Page numbers are one-based and must be within the PDF page range.")
        return tuple(number - 1 for number in selected)

    def _inspect_page(self, doc, page_index: int) -> PDFPageInfo:
        pymupdf = _pymupdf()
        page = doc.load_page(page_index)
        page_rect = page.rect
        if page_rect.width <= 0 or page_rect.height <= 0:
            raise PDFValidationError(f"Page {page_index + 1} has invalid dimensions.")
        text_dict = page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT, sort=True)
        spans: list[PDFTextSpan] = []
        lines: list[str] = []
        for block_index, block in enumerate(text_dict.get("blocks", ())):
            if block.get("type") != 0:
                continue
            for line_index, line in enumerate(block.get("lines", ())):
                pieces: list[str] = []
                for span_index, span in enumerate(line.get("spans", ())):
                    text = span.get("text", "")
                    if not text:
                        continue
                    box = tuple(float(v) for v in span.get("bbox", (0, 0, 0, 0)))
                    if len(box) != 4 or not all(math.isfinite(v) for v in box):
                        continue
                    try:
                        font_size = float(span.get("size", 0) or 0)
                    except (TypeError, ValueError):
                        font_size = 0.0
                    if not math.isfinite(font_size):
                        font_size = 0.0
                    spans.append(PDFTextSpan(
                        text=text[:100_000],
                        bbox=box,
                        font=str(span.get("font", ""))[:200],
                        font_size_pt=max(0, font_size),
                        block_index=block_index,
                        line_index=line_index,
                        span_index=span_index,
                    ))
                    pieces.append(text)
                    if len(spans) > self.config.max_spans_per_page:
                        raise PDFValidationError(
                            f"Page {page_index + 1} exceeds the configured text span limit."
                        )
                if pieces:
                    lines.append("".join(pieces))
        text = "\n".join(lines)
        fonts: list[PDFFontInfo] = []
        try:
            for item in doc.get_page_fonts(page_index, full=True):
                values = list(item)
                xref = int(values[0])
                fonts.append(PDFFontInfo(
                    xref=max(0, xref),
                    extension=str(values[1]) if len(values) > 1 else "",
                    font_type=str(values[2]) if len(values) > 2 else "",
                    name=str(values[3]) if len(values) > 3 else "",
                    resource_name=str(values[4]) if len(values) > 4 else "",
                    encoding=str(values[5]) if len(values) > 5 else "",
                ))
        except Exception:
            fonts = [
                PDFFontInfo(xref=0, name=name)
                for name in sorted({span.font for span in spans if span.font})
            ]
        try:
            has_images = bool(page.get_image_info())
        except Exception:
            has_images = False
        try:
            has_drawings = bool(page.get_drawings())
        except Exception:
            has_drawings = False
        try:
            has_annotations = bool(list(page.annots() or ())) or bool(list(page.widgets() or ()))
        except Exception:
            has_annotations = False
        return PDFPageInfo(
            page_number=page_index + 1,
            width_pt=float(page_rect.width),
            height_pt=float(page_rect.height),
            rotation=int(page.rotation) % 360,
            text=text,
            text_spans=tuple(spans),
            fonts=tuple(fonts),
            has_images=has_images,
            has_drawings=has_drawings,
            has_annotations=has_annotations,
        )

    def _template_margins(self, template_id: str) -> PageMargins | None:
        try:
            metadata = self.registry.get(template_id)
        except TemplateRegistryError:
            return None
        # IEEEtran controls its two-column margins; avoid applying single-column
        # geometry assumptions to it.
        if template_id == "ieee-conference":
            return None
        return metadata.formatting.as_document_formatting(template_id).margins

    def _layout_issues(
        self,
        info: PDFPageInfo,
        margins: PageMargins | None,
        template_id: str,
    ) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        outside = []
        for item in info.text_spans:
            x0, y0, x1, y1 = item.bbox
            if (x0 < -self.config.page_edge_tolerance_pt or
                    y0 < -self.config.page_edge_tolerance_pt or
                    x1 > info.width_pt + self.config.page_edge_tolerance_pt or
                    y1 > info.height_pt + self.config.page_edge_tolerance_pt):
                outside.append(item)
        if outside:
            issues.append(self._issue(
                info.page_number, "text_outside_page", "warning",
                f"{len(outside)} text span(s) extend beyond the visible page boundary.",
                "Inspect the rendered page and adjust the corresponding text or page geometry if clipping is visible.",
            ))
        if margins is not None:
            intrusions = []
            for item in info.text_spans:
                x0, y0, x1, y1 = item.bbox
                short_header_footer = len(item.text.strip()) <= 24 and (
                    y0 <= margins.top_pt + 12 or y1 >= info.height_pt - margins.bottom_pt - 12
                )
                if short_header_footer:
                    continue
                if (x0 < margins.left_pt - self.config.margin_tolerance_pt or
                        x1 > info.width_pt - margins.right_pt + self.config.margin_tolerance_pt or
                        y0 < margins.top_pt - self.config.margin_tolerance_pt or
                        y1 > info.height_pt - margins.bottom_pt + self.config.margin_tolerance_pt):
                    intrusions.append(item)
            if intrusions:
                issues.append(self._issue(
                    info.page_number, "margin_violation", "warning",
                    f"{len(intrusions)} text span(s) intrude into the template's expected content margins; this is a layout heuristic.",
                    "Review the page visually, especially headers, footers, equations, and multi-column regions, before changing margins.",
                ))
        if template_id != "ieee-conference":
            overlaps, capped = self._overlapping_spans(info.text_spans)
            if overlaps:
                issues.append(self._issue(
                    info.page_number, "possible_text_overlap", "warning",
                    f"Possible overlap between {overlaps} text span pair(s); this geometric check can flag intentional mathematical layout.",
                    "Inspect the rendered page before adjusting text, line spacing, or block placement.",
                ))
            if capped:
                issues.append(self._issue(
                    info.page_number, "resource_limit", "info",
                    "Overlap checking stopped at its bounded comparison limit.",
                    "Inspect this page visually if dense text or formula layout is important.",
                ))
        return issues

    def _overlapping_spans(self, spans: Sequence[PDFTextSpan]) -> tuple[int, bool]:
        ordered = sorted(spans, key=lambda item: item.bbox[0])
        found = 0
        checks = 0
        for index, first in enumerate(ordered):
            ax0, ay0, ax1, ay1 = first.bbox
            area_a = max(0, ax1 - ax0) * max(0, ay1 - ay0)
            if not area_a:
                continue
            for second_index in range(index + 1, len(ordered)):
                second = ordered[second_index]
                bx0, by0, bx1, by1 = second.bbox
                if bx0 >= ax1:
                    break
                checks += 1
                if checks > self.config.max_overlap_checks_per_page:
                    return found, True
                if first.block_index == second.block_index or _normalize_text(first.text) == _normalize_text(second.text):
                    continue
                if any(token in (first.font + second.font).casefold() for token in ("math", "symbol", "cmsy", "cmmi")):
                    continue
                width = max(0.0, min(ax1, bx1) - max(ax0, bx0))
                height = max(0.0, min(ay1, by1) - max(ay0, by0))
                area_b = max(0.0, bx1 - bx0) * max(0.0, by1 - by0)
                denominator = min(area_a, area_b)
                if denominator and width * height / denominator >= 0.80:
                    found += 1
        return found, False

    def _compiler_issues(self, result: CompilationResult) -> list[ValidationIssue]:
        issues = []
        for error in result.errors:
            if error.category == "unresolved_reference":
                issues.append(self._issue(
                    None, "unresolved_reference", "error",
                    error.message or "Compiler reported unresolved citations or references.",
                    "Resolve the cited reference IDs and recompile before distributing the document.",
                ))
            elif error.category == "resource_limit":
                issues.append(self._issue(
                    None, "resource_limit", "error", error.message,
                    "Reduce document or asset size, or adjust the configured compilation limits.",
                ))
            elif result.status == "failed":
                issues.append(self._issue(
                    None, "compiler_error", "error", error.message,
                    "Resolve the compiler diagnostic and recompile the document.",
                ))
        for warning in result.warnings:
            if warning.code == "overfull_box":
                issues.append(self._issue(
                    None, "latex_overflow", "warning",
                    warning.message,
                    "Inspect the cited page visually and revise line length, table width, or figure placement if content is clipped.",
                ))
        return issues

    @staticmethod
    def _issue(
        page_number: int | None,
        issue_type: ValidationIssueType,
        severity: ValidationSeverity,
        description: str,
        correction: str,
    ) -> ValidationIssue:
        return ValidationIssue(
            page_number=page_number,
            issue_type=issue_type,
            severity=severity,
            description=description[:500],
            suggested_correction=correction[:500],
        )

    @staticmethod
    def _report(
        result: CompilationResult,
        total_pages: int,
        pages_checked: int,
        issues: Sequence[ValidationIssue],
    ) -> ValidationReport:
        status: ValidationStatus = (
            "failed" if any(issue.severity == "error" for issue in issues)
            else "warning" if any(issue.severity == "warning" for issue in issues)
            else "passed"
        )
        return ValidationReport(
            status=status,
            compilation_id=result.compilation_id,
            total_pages=total_pages,
            pages_checked=pages_checked,
            issues=tuple(issues),
        )
