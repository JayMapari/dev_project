# PDF Rendering and Quality Validation

This standalone module accepts Module 06's CompilationResult; it does not change the PDF, research content, workflow, API, or frontend. PyMuPDF renders one selected page at a time and extracts page dimensions, text boxes, and font resources.

## Public interface

~~~python
from document_generation.compilation import (
    PDFQualityValidator, PDFValidationConfig,
)

validator = PDFQualityValidator(PDFValidationConfig(default_dpi=144))
report = validator.validate(compilation_result, document=validated_document)
page = validator.render_page(compilation_result, 1)
inspection = validator.inspect(compilation_result, page_range=(1, 2))

with open("page-1.png", "wb") as output:
    output.write(page.png_bytes)
~~~

- PDFQualityValidator.validate(result, document=None, expected_content=(), expected_margins=None, allow_blank_pages=()) returns a ValidationReport.
- render_page(...) renders one one-based page number.
- render_pages(..., pages=(1, 4)) or render_pages(..., page_range=(2, 5)) yields pages incrementally. It does not render unselected pages, and callers can write each PNG before requesting the next.
- inspect(..., pages=...) returns page dimensions in PDF points, extracted text, text span bounding boxes, font names/types/encodings, image presence, drawings, and annotations.
- PDFValidationConfig caps PDF bytes, page count, text and span extraction, DPI, raster pixels, PNG bytes, and overlap comparisons.

Bounding boxes use PyMuPDF's page coordinate system: points from the displayed page's top-left. page_range endpoints and page_number fields are one-based and inclusive.

## Validation behavior

Definite errors include an empty, invalid, unreadable, or encrypted PDF; an exceeded resource limit; and compiler-reported unresolved citations/references. Missing expected text anchors are warnings because glyph extraction can differ for equations, image text, and unusual font encodings. If a Document is passed, title, abstract, section headings, paragraphs, list entries, captions, appendix headings, and reference titles are checked. Equation source, code, figure pixels, and table cell contents are not treated as plain-text anchors. Alternatively, pass only selected expected_content phrases.

Layout findings are heuristics and are warnings: text outside the page, template-margin intrusions, possible overlapping text spans, and blank pages. Short running headers/footers are ignored by the margin check; IEEE two-column pages skip single-column margin/overlap assumptions. Image, vector drawing, annotation, and form-widget pages are not marked blank. Intentional blank pages can be listed in allow_blank_pages. Compiler overfull_box warnings are reported as LaTeX overflow warnings.

The validator never changes or rewrites the source PDF. ValidationReport.status is passed, warning, or failed; a report fails only when it contains an error severity issue.

## Resource limits and tests

The default maximums are 30 MB per PDF, 500 pages, 300 DPI, 12 million pixels per rendered page, 30 MB per PNG, 2 million extracted text characters, and 50,000 text spans per inspection. Rasterization and validation process one page at a time. PyMuPDF is pinned as PyMuPDF==1.28.2 in requirements.txt; this release exposes the classic PyMuPDF page rendering and structured text APIs without pulling optional layout/ML packages.

Create a CompilationResult from a successful local or container compilation and pass it directly to the validator. For focused tests, tests/test_pdf_quality.py generates a small ReportLab fixture PDF with known text, a margin intrusion, and an intentional blank page; the fixture is clearly marked as test-generated and contains no research data.

PyMuPDF is dual-licensed under AGPLv3 or a commercial license. Review the [official licensing terms](https://pymupdf.io/licensing) before shipping it in a proprietary or hosted product.

## Limitations

- Layout decisions such as margin intrusions, overlaps, and blank pages require visual review; the report does not claim publication compliance.
- Image-only text is not OCR-checked. A page with a visible image is not considered blank.
- PyMuPDF's native parser can allocate memory for a malformed/compressed PDF internally. File-size, page, span, character, and per-page raster limits reduce exposure but do not replace OS-level process memory limits for hostile PDFs.
- CompilationResult does not carry all document formatting overrides. Pass expected_margins explicitly when the rendered document used custom margins.
- The document compiler is not invoked by this module. Use existing Module 06 or ContainerPDFCompiler first, then validate its result.
