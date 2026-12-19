"""Validation, serialization, and adapter tests for Module 02 documents."""
from __future__ import annotations

from copy import deepcopy

import pytest
from pydantic import ValidationError

from document_generation import (
    Appendix,
    Citation,
    CodeBlock,
    Document,
    DocumentLimits,
    EquationBlock,
    ExtensionBlock,
    FigureBlock,
    FormattingConfig,
    FormattingOverrides,
    ListBlock,
    ParagraphBlock,
    ResearchOutputAdapterError,
    TableBlock,
    research_output_to_document,
)


def valid_document() -> dict:
    return {
        "metadata": {
            "document_id": "doc-001", "title": "A Structured Paper",
            "document_type": "research_paper", "language": "en",
            "keywords": ["agents", "workplace"],
            "created_at": "2026-12-19T10:00:00Z", "schema_version": "1.0",
        },
        "authors": [{"name": "Example Student", "affiliation": "Example College"}],
        "content": {
            "abstract": [{"type": "paragraph", "text": "A short, source-based summary."}],
            "sections": [{
                "section_id": "sec-intro", "title": "Introduction",
                "content_blocks": [
                    {"type": "paragraph", "text": "See Fig. 1 and Table 1.",
                     "citations": [{"reference_ids": ["ref-1"]}],
                     "figure_refs": ["fig-1"], "table_refs": ["tbl-1"]},
                    {"type": "list", "ordered": True, "items": [
                        {"text": "A listed point", "citations": [{"reference_ids": ["ref-1"]}]},
                    ]},
                    {"type": "table", "table_id": "tbl-1", "columns": ["Aspect", "Result"],
                     "rows": [["Automation", "Task change"]]},
                    {"type": "figure", "figure_id": "fig-1", "caption": "Workflow diagram",
                     "alt_text": "A simple workflow", "asset_ref": "asset-1"},
                    {"type": "equation", "equation": "y = f(x)", "label": "eq-1"},
                    {"type": "code", "code": "print('evidence')", "language": "python"},
                    {"type": "extension", "extension_type": "custom.graph",
                     "data": {"nodes": ["a", "b"]}},
                ],
                "subsections": [{
                    "section_id": "sec-context", "title": "Context",
                    "content_blocks": [{"type": "paragraph", "text": "Nested section content."}],
                }],
            }],
            "references": [{
                "reference_id": "ref-1", "reference_type": "journal_article",
                "title": "A Useful Study", "authors": [{"name": "A. Researcher"}],
                "publication_year": 2024, "publisher_or_journal": "Example Journal",
                "doi": "10.1234/example", "source_url": "https://example.org/study",
            }],
            "appendices": [{
                "appendix_id": "app-A", "title": "Supplementary Material",
                "content_blocks": [{"type": "paragraph", "text": "Appendix content."}],
            }],
            "research_findings": [{
                "finding_id": "finding-1", "reference_id": "ref-1",
                "title": "A Useful Study", "source_url": "https://example.org/study",
                "text": "A source excerpt.", "source_data": {"credibility_score": 90},
            }],
        },
        "formatting": {"template_id": "generic", "columns": 2},
    }


def test_valid_document_supports_nested_sections_and_each_typed_block():
    document = Document.model_validate(valid_document())

    blocks = document.content.sections[0].content_blocks
    assert document.content.sections[0].subsections[0].title == "Context"
    assert isinstance(blocks[0], ParagraphBlock)
    assert isinstance(blocks[1], ListBlock)
    assert isinstance(blocks[2], TableBlock)
    assert isinstance(blocks[3], FigureBlock)
    assert isinstance(blocks[4], EquationBlock)
    assert isinstance(blocks[5], CodeBlock)
    assert isinstance(blocks[6], ExtensionBlock)
    assert isinstance(document.content.appendices[0], Appendix)
    assert document.content.research_findings[0].reference_id == "ref-1"


def test_required_fields_and_empty_titles_are_rejected():
    payload = valid_document()
    del payload["metadata"]["title"]
    with pytest.raises(ValidationError, match="title"):
        Document.model_validate(payload)

    payload = valid_document()
    payload["metadata"]["title"] = "   "
    with pytest.raises(ValidationError):
        Document.model_validate(payload)


def test_duplicate_reference_and_section_identifiers_are_rejected():
    payload = valid_document()
    payload["content"]["references"].append(deepcopy(payload["content"]["references"][0]))
    with pytest.raises(ValidationError, match="reference IDs must be unique"):
        Document.model_validate(payload)

    payload = valid_document()
    payload["content"]["sections"][0]["subsections"][0]["section_id"] = "sec-intro"
    with pytest.raises(ValidationError, match="section IDs must be unique"):
        Document.model_validate(payload)


def test_unresolved_citations_and_finding_references_are_rejected():
    payload = valid_document()
    payload["content"]["sections"][0]["content_blocks"][0]["citations"][0]["reference_ids"] = ["missing"]
    with pytest.raises(ValidationError, match="unknown reference ID"):
        Document.model_validate(payload)

    payload = valid_document()
    payload["content"]["research_findings"][0]["reference_id"] = "missing"
    with pytest.raises(ValidationError, match="research finding.*unknown reference ID"):
        Document.model_validate(payload)


def test_figure_and_table_references_must_resolve():
    payload = valid_document()
    payload["content"]["sections"][0]["content_blocks"][0]["figure_refs"] = ["fig-missing"]
    with pytest.raises(ValidationError, match="unknown figure ID"):
        Document.model_validate(payload)

    payload = valid_document()
    payload["content"]["sections"][0]["content_blocks"][0]["table_refs"] = ["tbl-missing"]
    with pytest.raises(ValidationError, match="unknown table ID"):
        Document.model_validate(payload)


def test_table_dimensions_and_citation_offsets_are_validated():
    payload = valid_document()
    payload["content"]["sections"][0]["content_blocks"][2]["rows"][0] = ["one cell"]
    with pytest.raises(ValidationError, match="expected 2"):
        Document.model_validate(payload)

    with pytest.raises(ValidationError, match="end_offset exceeds"):
        ParagraphBlock(text="short", citations=[Citation(
            reference_ids=["ref-1"], start_offset=0, end_offset=99,
        )])


@pytest.mark.parametrize("formatting", [
    {"columns": 4}, {"orientation": "diagonal"}, {"font_size_pt": 100},
    {"margins": {"top_pt": -1}}, {"page_numbering": {"position": "middle"}},
])
def test_invalid_formatting_values_are_rejected(formatting):
    payload = valid_document()
    payload["formatting"].update(formatting)
    with pytest.raises(ValidationError):
        Document.model_validate(payload)


def test_reference_urls_are_http_or_https_only():
    payload = valid_document()
    payload["content"]["references"][0]["source_url"] = "javascript:alert(1)"
    with pytest.raises(ValidationError):
        Document.model_validate(payload)

    payload = valid_document()
    payload["content"]["references"][0]["source_url"] = "https://user:secret@example.org/study"
    with pytest.raises(ValidationError, match="credentials"):
        Document.model_validate(payload)


def test_serialization_round_trip_and_schema_generation():
    document = Document.model_validate(valid_document())
    json_text = document.model_dump_json()
    restored = Document.model_validate_json(json_text)

    assert restored == document
    assert restored.model_dump(mode="json")["metadata"]["schema_version"] == "1.0"
    assert Document.model_json_schema()["properties"]["content"]["$ref"].endswith("DocumentContent")


def test_document_limits_are_configurable_for_size_blocks_and_nesting():
    payload = valid_document()
    with pytest.raises(ValidationError, match="maximum size"):
        Document.model_validate(payload, context={
            "document_limits": DocumentLimits(max_document_chars=20),
        })

    payload = valid_document()
    nested = payload["content"]["sections"][0]["subsections"][0]
    nested["subsections"] = [{
        "section_id": "sec-deep", "title": "Too Deep",
        "content_blocks": [{"type": "paragraph", "text": "Depth test."}],
    }]
    with pytest.raises(ValidationError, match="section nesting exceeds"):
        Document.model_validate(payload, context={
            "document_limits": DocumentLimits(max_section_depth=1),
        })

    with pytest.raises(ValidationError, match="content block count"):
        Document.model_validate(valid_document(), context={
            "document_limits": DocumentLimits(max_content_blocks=1),
        })
    with pytest.raises(ValidationError, match="reference count"):
        Document.model_validate(valid_document(), context={
            "document_limits": DocumentLimits(max_references=0),
        })


def test_template_overrides_replace_only_fields_explicitly_supplied():
    original = FormattingConfig()
    updated = original.apply_template_overrides(FormattingOverrides(
        template_id="ieee-conference", page_size="Letter", columns=2,
    ))

    assert updated.template_id == "ieee-conference"
    assert updated.page_size == "Letter" and updated.columns == 2
    assert original.columns == 1 and original.page_size == "A4"
    with pytest.raises(ValidationError, match="cannot be null"):
        FormattingOverrides(columns=None)


def test_adapter_converts_paper_and_preserves_findings_and_numeric_citations():
    finding = {
        "url": "https://example.org/study", "title": "A Useful Study",
        "content": "Original source excerpt.", "credibility_score": 91,
        "source_metadata": {"publisher": "Example Journal"},
    }
    document = research_output_to_document({
        "output_format": "ieee_paper", "user_query": "AI agents at work",
        "paper_details": {"author_name": "Example Student", "department": "Computing"},
        "final_paper": {
            "document_type": "ieee_style_research_paper_draft",
            "title": "AI Agents at Work", "abstract": "A summary.", "keywords": ["agents"],
            "sections": [
                {"title": "Introduction", "content": "Prior work reports a change [1]."},
                {"title": "Conclusion", "content": "The finding is qualified."},
            ],
            "references": [{"title": "A Useful Study", "url": "https://example.org/study",
                            "author": "A. Researcher", "published_date": "2024-06-01"}],
        },
        "research_findings": [finding],
    })

    assert document.metadata.document_type == "ieee_style_research_paper_draft"
    assert document.authors[0].name == "Example Student"
    assert document.content.sections[0].content_blocks[0].citations[0].reference_ids == ["ref-0001"]
    assert document.content.references[0].publication_year == 2024
    assert document.content.research_findings[0].source_data == finding
    assert document.content.research_findings[0].reference_id == "ref-0001"


def test_adapter_maps_report_url_citations_and_keeps_unknown_reference_metadata_optional():
    document = research_output_to_document({
        "user_query": "Research question",
        "final_report": {
            "executive_summary": "A concise summary.",
            "sections": [{
                "title": "Evidence", "content": "The source supports the point (https://example.org/fact).",
            }],
            "conclusion": "A careful conclusion.",
            "references": [{"url": "https://example.org/fact"}],
        },
    })

    assert document.metadata.title == "Research question"
    assert document.content.abstract[0].text == "A concise summary."
    assert document.content.references[0].title is None
    assert document.content.references[0].authors == []
    assert document.content.references[0].publication_year is None
    assert document.content.sections[0].content_blocks[0].citations[0].reference_ids == ["ref-0001"]
    assert document.content.sections[-1].title == "Conclusion"


def test_adapter_turns_markdown_lists_tables_and_code_into_typed_blocks():
    document = research_output_to_document({
        "user_query": "A formatted report",
        "final_report": {
            "sections": [{"title": "Results", "content": (
                "Summary paragraph.\n\n"
                "- First finding [1]\n- Second finding\n\n"
                "| Method | Outcome |\n|---|---|\n| A | Supported [1] |\n\n"
                "```python\nprint('ok')\n```"
            )}],
            "references": [{"url": "https://example.org/evidence"}],
        },
    })

    blocks = document.content.sections[0].content_blocks
    assert isinstance(blocks[0], ParagraphBlock)
    assert isinstance(blocks[1], ListBlock) and len(blocks[1].items) == 2
    assert blocks[1].items[0].citations[0].reference_ids == ["ref-0001"]
    assert isinstance(blocks[2], TableBlock) and blocks[2].rows[0] == ["A", "Supported [1]"]
    assert blocks[2].citations[0].reference_ids == ["ref-0001"]
    assert isinstance(blocks[3], CodeBlock) and blocks[3].language == "python"


def test_adapter_enriches_reference_only_from_matching_original_source_record():
    document = research_output_to_document({
        "user_query": "Evidence review",
        "final_report": {
            "sections": [{"title": "Evidence", "content": "A documented point."}],
            "references": [{"url": "https://example.org/study"}],
        },
        "research_findings": [{
            "url": "https://example.org/study", "title": "Original title",
            "author": "A. Researcher", "published_date": "2021-04-05",
            "source_metadata": {"publisher": "Example Journal", "doi": "10.1234/example"},
        }],
    })

    reference = document.content.references[0]
    assert reference.title == "Original title"
    assert reference.authors[0].name == "A. Researcher"
    assert reference.publication_year == 2021
    assert reference.publisher_or_journal == "Example Journal"
    assert reference.doi == "10.1234/example"


def test_adapter_returns_pathful_errors_for_unresolved_citations_and_bad_urls():
    base = {
        "final_paper": {
            "title": "Paper", "sections": [{"title": "Introduction", "content": "Missing source [2]."}],
            "references": [{"title": "Only source", "url": "https://example.org/one"}],
        },
    }
    with pytest.raises(ResearchOutputAdapterError, match=r"sections\[0\].content.*only 1 references"):
        research_output_to_document(base)

    base["final_paper"]["sections"][0]["content"] = "A statement."
    base["final_paper"]["references"][0]["url"] = "file:///private/data"
    with pytest.raises(ResearchOutputAdapterError, match=r"references\[0\].url.*HTTP or HTTPS"):
        research_output_to_document(base)


def test_adapter_supports_existing_direct_report_model_and_explicit_formatting():
    from agents.writer import Report

    report = Report(
        executive_summary="Summary.", sections=[], conclusion="Conclusion.", references=[],
    )
    document = research_output_to_document(
        {"user_query": "Existing report", "final_report": report},
        formatting={"template_id": "custom", "columns": 1},
    )
    assert document.metadata.title == "Existing report"
    assert document.content.sections[0].title == "Conclusion"
    assert document.formatting.template_id == "custom"

