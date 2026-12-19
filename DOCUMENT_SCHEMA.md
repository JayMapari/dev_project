# Document schema (Module 02)

`document_generation` defines renderer-independent Pydantic v2 models for a document assembled by a future document-generation subsystem. It does not render files, call an LLM, or alter the existing research workflow.

## Architecture

```text
Document
├── metadata: DocumentMetadata
├── authors: list[AuthorMetadata]
├── content: DocumentContent
│   ├── abstract: list[ParagraphBlock]
│   ├── sections: list[Section] ── nested subsections
│   ├── references: list[Reference]
│   ├── appendices: list[Appendix]
│   └── research_findings: list[ResearchFinding]
└── formatting: FormattingConfig
```

Content and formatting are independent models. `ContentBlock` is a discriminated union selected by its `type` field. It supports paragraphs, lists, tables, figures, equations, code, and extension blocks for JSON-safe future block types. Sections do not require academic names; they only require a title and content or subsections.

## Public interfaces

- `Document`, `DocumentMetadata`, `AuthorMetadata`, `DocumentContent`: document data and ownership metadata.
- `Section`, `Appendix`, and the content block models: the typed document tree.
- `Reference` and `Citation`: bibliographic data and in-text links by `reference_id`.
- `FormattingConfig`, `FormattingOverrides`, `PageMargins`, `PageNumbering`, `HeaderFooterConfig`: renderer-neutral output settings.
- `DocumentLimits`: configurable input-size, nesting, block-count, and reference-count limits. Pass it as Pydantic validation context: `Document.model_validate(data, context={"document_limits": limits})`.
- `research_output_to_document(...)`: adapter for the current report, paper, and full research-state payloads.

Pydantic's `model_validate`, `model_dump`, `model_dump_json`, `model_validate_json`, and `model_json_schema` work directly with these models. The schema version is `metadata.schema_version`.

Template settings use a shallow, explicit override rule: only fields present in a `FormattingOverrides` object replace the same top-level fields in `FormattingConfig`; supplying a nested `margins`, `header`, `footer`, or numbering object replaces that whole object. The returned value is validated again.

## Validation behavior

- Required titles and section content are non-empty; unknown model fields are rejected.
- Document, section, figure, table, appendix, and reference identifiers use constrained strings. Default document, section, figure, and table IDs use UUID strings; adapter-generated reference and finding IDs use ordered labels.
- Reference IDs are unique. Each citation and research-finding reference ID must resolve to a document reference.
- `source_url` accepts valid HTTP or HTTPS URLs. Email and ORCID shapes are checked when present. Missing bibliographic fields stay absent.
- Table rows must have the same number of cells as the table columns.
- Paragraphs and list items can refer to figure and table IDs; every such ID must be declared in the document.
- Formatting values, page margins, orientation, columns, and numbering positions are constrained.
- Validation limits default to 1,000,000 content characters, 8 section levels, 5,000 content blocks, 2,000 references, and 64 levels of JSON nesting. Callers can lower or raise these values within the bounds in `DocumentLimits`.
- `ResearchFinding.source_data` preserves the original JSON-compatible research record. Retrieved text and extension data remain untrusted content; this schema does not execute, sanitize, verify, or assert the accuracy of that data.

## Example document JSON

```json
{
  "metadata": {
    "document_id": "paper-2026-001",
    "title": "AI Agents in the Workplace",
    "subtitle": null,
    "document_type": "research_paper",
    "language": "en",
    "keywords": ["AI agents", "workplace"],
    "created_at": "2026-12-19T10:00:00Z",
    "schema_version": "1.0"
  },
  "authors": [{
    "name": "Example Student",
    "affiliation": "Computer Engineering, Example College",
    "email": null,
    "orcid": null
  }],
  "content": {
    "abstract": [{"type": "paragraph", "text": "A source-based summary."}],
    "sections": [{
      "section_id": "intro",
      "title": "Introduction",
      "content_blocks": [{
        "type": "paragraph",
        "text": "The cited evidence describes changes to workplace tasks [1].",
        "citations": [{"reference_ids": ["ref-1"]}]
      }],
      "subsections": []
    }],
    "references": [{
      "reference_id": "ref-1",
      "reference_type": "journal_article",
      "title": "An Example Study",
      "authors": [{"name": "A. Researcher"}],
      "publication_year": 2024,
      "publisher_or_journal": "Example Journal",
      "doi": null,
      "source_url": "https://example.org/study"
    }],
    "appendices": [],
    "research_findings": []
  },
  "formatting": {
    "template_id": "ieee-conference",
    "page_size": "Letter",
    "orientation": "portrait",
    "columns": 2,
    "font_family": "Times New Roman",
    "font_size_pt": 10,
    "line_spacing": 1,
    "margins": {"top_pt": 54, "right_pt": 54, "bottom_pt": 54, "left_pt": 54},
    "citation_style": "ieee_numeric",
    "page_numbering": {"enabled": true, "position": "bottom-center", "start_at": 1},
    "header": {"enabled": false, "left": "", "center": "", "right": ""},
    "footer": {"enabled": false, "left": "", "center": "", "right": ""}
  }
}
```

## Research output adapter

The adapter accepts either a writer result such as `final_paper`, a `final_report`, or the full research state containing one of those artifacts and `research_findings`:

```python
from document_generation import research_output_to_document

document = research_output_to_document(research_state)
json_payload = document.model_dump(mode="json")
```

The adapter keeps section wording, maps existing numeric and URL citations to document reference IDs, copies original source findings into `content.research_findings`, and carries their raw records in `source_data`. It uses available titles and the original query for document metadata. It does not fill missing authors, DOI values, dates, or source facts. Invalid URLs, unresolved numeric references, and incompatible section structures raise `ResearchOutputAdapterError` with a path and a concise validation reason.

## Future Module 03 interface

After the existing writer produces `final_report` or `final_paper`, Module 03 can call `research_output_to_document(state)`, then pass the validated `Document` to a template renderer. A future LangGraph integration can store `document.model_dump(mode="json")` under a new state key. Rendering and API response contracts remain outside this module.
