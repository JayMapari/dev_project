"""Compile a small representative document with each bundled template."""
from __future__ import annotations

import os
import sys

from document_generation import Document, DocumentTemplateRenderer, TemplateRegistry
from document_generation.compilation import CompilationConfig, ContainerPDFCompiler


TEMPLATES = (
    ("general-research-paper", "research_paper"),
    ("ieee-conference", "ieee_research_paper"),
    ("technical-report", "technical_report"),
    ("literature-review", "literature_review"),
)


def main() -> int:
    service_url = os.environ.get("DOCUMENT_COMPILER_URL", "")
    if not service_url:
        print("Set DOCUMENT_COMPILER_URL in the API container environment.", file=sys.stderr)
        return 2
    registry = TemplateRegistry()
    renderer = DocumentTemplateRenderer(registry)
    compiler = ContainerPDFCompiler(
        service_url,
        config=CompilationConfig(backend="pdflatex", distribution="texlive"),
    )
    failed = False
    for template_id, document_type in TEMPLATES:
        document = Document.model_validate({
            "metadata": {
                "document_id": f"docker-check-{template_id}",
                "title": "Container compilation check",
                "document_type": document_type,
            },
            "content": {
                "abstract": [{"type": "paragraph", "text": "A minimal compilation fixture."}],
                "sections": [{
                    "section_id": "sec-introduction",
                    "title": "Introduction",
                    "content_blocks": [{"type": "paragraph", "text": "The TeX Live worker produced this test document."}],
                }],
            },
        })
        rendered = renderer.render(document, registry.get(template_id))
        result = compiler.compile_document(rendered)
        if result.status != "succeeded" or not result.artifact_bytes:
            failed = True
            categories = ", ".join(issue.category for issue in result.errors) or "no structured error"
            print(f"FAIL {template_id}: {categories}")
            continue
        print(f"PASS {template_id}: {result.page_count} page(s), {result.duration_ms} ms, {result.output_file_size_bytes} bytes")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
