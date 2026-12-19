"""Adapters from the existing research result contracts to :mod:`schema`."""
from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from pydantic import AnyHttpUrl, BaseModel, TypeAdapter, ValidationError

from document_generation.schema import (
    Appendix,
    AuthorMetadata,
    Citation,
    CodeBlock,
    Document,
    DocumentContent,
    DocumentLimits,
    DocumentMetadata,
    EquationBlock,
    ExtensionBlock,
    FormattingConfig,
    FigureBlock,
    ListBlock,
    ListItem,
    ParagraphBlock,
    Reference,
    ResearchFinding,
    Section,
    TableBlock,
)

_HTTP_URL = TypeAdapter(AnyHttpUrl)
_NUMERIC_CITATION = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")
_URL = re.compile(r"https?://[^\s<>()\[\]{}]+", re.I)
_YEAR = re.compile(r"^(\d{4})(?:[-/].*)?$")
_LIST_ITEM = re.compile(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)(.+)$")
_ORDERED_ITEM = re.compile(r"^\s*\d+[.)]\s+(.+)$")
_REFERENCE_TYPES = {
    "journal_article", "conference_paper", "book", "book_chapter", "report",
    "thesis", "web", "dataset", "other",
}


class ResearchOutputAdapterError(ValueError):
    """Research output could not be represented without losing structure."""


def _as_mapping(value: Any, path: str) -> dict[str, Any]:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    if not isinstance(value, Mapping):
        raise ResearchOutputAdapterError(f"{path} must be an object")
    return dict(value)


def _as_rows(value: Any, path: str) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ResearchOutputAdapterError(f"{path} must be a list")
    result = []
    for index, row in enumerate(value):
        result.append(_as_mapping(row, f"{path}[{index}]"))
    return result


def _clean_text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _validated_url(value: Any, path: str) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, (str, AnyHttpUrl)):
        raise ResearchOutputAdapterError(f"{path} must be an HTTP or HTTPS URL")
    try:
        parsed = _HTTP_URL.validate_python(value)
        if parsed.username is not None or parsed.password is not None:
            raise ResearchOutputAdapterError(f"{path} must not contain URL credentials")
        return str(parsed)
    except ValidationError as exc:
        raise ResearchOutputAdapterError(f"{path} must be a valid HTTP or HTTPS URL") from exc


def _publication_year(row: dict[str, Any]) -> int | None:
    value = row.get("publication_year")
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    text = _clean_text(value) or _clean_text(row.get("published_date"))
    if text is None:
        return None
    match = _YEAR.fullmatch(text)
    return int(match.group(1)) if match else None


def _author_rows(value: Any, path: str) -> list[dict[str, str]]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    elif isinstance(value, Mapping):
        value = [value]
    if not isinstance(value, list):
        raise ResearchOutputAdapterError(f"{path} must be a name or list of authors")
    authors: list[dict[str, str]] = []
    for index, item in enumerate(value):
        if isinstance(item, str):
            if item.strip():
                authors.append({"name": item.strip()})
            continue
        author = _as_mapping(item, f"{path}[{index}]")
        unknown = set(author) - {"name", "affiliation", "email", "orcid"}
        if unknown:
            raise ResearchOutputAdapterError(
                f"{path}[{index}] contains unsupported author field(s): {', '.join(sorted(unknown))}"
            )
        mapped = {key: author[key] for key in ("name", "affiliation", "email", "orcid")
                  if isinstance(author.get(key), str) and author[key].strip()}
        if "name" not in mapped:
            raise ResearchOutputAdapterError(f"{path}[{index}].name is required")
        authors.append(mapped)
    return authors


def _reference_from_row(row: dict[str, Any], reference_id: str, path: str) -> tuple[dict[str, Any], str | None]:
    url = _validated_url(row.get("source_url") or row.get("url"), f"{path}.url")
    source_metadata = row.get("source_metadata") or row.get("metadata") or {}
    source_metadata = source_metadata if isinstance(source_metadata, Mapping) else {}
    reference_type = row.get("reference_type") or row.get("source_type") or row.get("genre") or "other"
    if not isinstance(reference_type, str):
        if row.get("reference_type") is not None:
            raise ResearchOutputAdapterError(f"{path}.reference_type must be text")
        reference_type = "other"
    if reference_type not in _REFERENCE_TYPES:
        if row.get("reference_type"):
            raise ResearchOutputAdapterError(f"{path}.reference_type is unsupported: {reference_type}")
        reference_type = "web" if url else "other"
    authors = row.get("authors", source_metadata.get("authors"))
    if authors is None:
        authors = row.get("author", source_metadata.get("author"))
    publisher = (_clean_text(row.get("publisher_or_journal")) or _clean_text(row.get("publisher"))
                 or _clean_text(row.get("journal")) or _clean_text(source_metadata.get("publisher"))
                 or _clean_text(source_metadata.get("site_name")))
    doi = _clean_text(row.get("doi")) or _clean_text(source_metadata.get("doi"))
    publication = row.get("publication_year", row.get("published_date"))
    if publication is None:
        publication = source_metadata.get("publication_date")
    mapped: dict[str, Any] = {
        "reference_id": row.get("reference_id") or reference_id,
        "reference_type": reference_type,
        "title": _clean_text(row.get("title")) or _clean_text(source_metadata.get("title")),
        "authors": _author_rows(authors, f"{path}.authors"),
        "publication_year": _publication_year({"publication_year": publication}),
        "publisher_or_journal": publisher,
        "doi": doi,
        "source_url": url,
    }
    return mapped, url


def _citations_in_text(
    text: str,
    *,
    numeric_reference_ids: list[str],
    url_reference_ids: dict[str, str],
    path: str,
) -> list[Citation]:
    citations: list[Citation] = []
    for match in _NUMERIC_CITATION.finditer(text):
        indexes = [int(number.strip()) for number in match.group(1).split(",")]
        missing = [number for number in indexes if number < 1 or number > len(numeric_reference_ids)]
        if missing:
            raise ResearchOutputAdapterError(
                f"{path} cites reference number(s) {', '.join(map(str, missing))}, "
                f"but only {len(numeric_reference_ids)} references were provided"
            )
        citations.append(Citation(
            reference_ids=[numeric_reference_ids[number - 1] for number in indexes],
            start_offset=match.start(), end_offset=match.end(),
        ))
    for match in _URL.finditer(text):
        raw_url = match.group(0).rstrip(".,;:!?\"'")
        try:
            url = str(_HTTP_URL.validate_python(raw_url))
        except ValidationError:
            continue
        reference_id = url_reference_ids.get(url)
        if reference_id is not None and not any(reference_id in item.reference_ids for item in citations):
            citations.append(Citation(
                reference_ids=[reference_id], start_offset=match.start(), end_offset=match.start() + len(raw_url),
            ))
    return citations


def _paragraph(text: str, *, numeric_ids: list[str], url_ids: dict[str, str], path: str) -> ParagraphBlock:
    return ParagraphBlock(
        text=text,
        citations=_citations_in_text(text, numeric_reference_ids=numeric_ids, url_reference_ids=url_ids, path=path),
    )


def _blocks_from_text(text: str, *, numeric_ids: list[str], url_ids: dict[str, str], path: str) -> list[Any]:
    """Convert common Markdown prose constructs without rewriting their text."""
    blocks: list[Any] = []
    lines = text.splitlines()
    paragraph: list[str] = []
    index = 0

    def flush_paragraph() -> None:
        value = "\n".join(paragraph).strip()
        if value:
            figure = re.fullmatch(r"!\[([^\]]*)\]\((https?://[^\s)]+)\)", value, re.I)
            if figure:
                asset_url = _validated_url(figure.group(2), f"{path}.figure_url")
                citations = [Citation(reference_ids=citation.reference_ids)
                             for citation in _citations_in_text(
                                 figure.group(2), numeric_reference_ids=numeric_ids,
                                 url_reference_ids=url_ids, path=f"{path}.figure_url",
                             )]
                blocks.append(FigureBlock(
                    caption=figure.group(1).strip() or "Figure",
                    alt_text=figure.group(1).strip() or None,
                    source_url=asset_url,
                    citations=citations,
                ))
            else:
                blocks.append(_paragraph(value, numeric_ids=numeric_ids, url_ids=url_ids,
                                         path=f"{path}.paragraph[{len(blocks)}]"))
        paragraph.clear()

    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if not stripped:
            flush_paragraph()
            index += 1
            continue

        fence = re.fullmatch(r"```([A-Za-z0-9_+.-]{0,40})\s*", stripped)
        if fence:
            flush_paragraph()
            code_lines: list[str] = []
            index += 1
            while index < len(lines) and lines[index].strip() != "```":
                code_lines.append(lines[index])
                index += 1
            if index == len(lines):
                raise ResearchOutputAdapterError(f"{path} contains an unterminated fenced code block")
            blocks.append(CodeBlock(code="\n".join(code_lines), language=fence.group(1) or None))
            index += 1
            continue

        if stripped == "$$":
            flush_paragraph()
            equation_lines: list[str] = []
            index += 1
            while index < len(lines) and lines[index].strip() != "$$":
                equation_lines.append(lines[index])
                index += 1
            if index == len(lines):
                raise ResearchOutputAdapterError(f"{path} contains an unterminated display equation")
            blocks.append(EquationBlock(equation="\n".join(equation_lines), display="block"))
            index += 1
            continue

        if (stripped.startswith("|") and index + 1 < len(lines)
                and lines[index + 1].strip().startswith("|")
                and re.search(r"\|\s*:?-{3,}:?\s*\|", lines[index + 1])):
            flush_paragraph()
            table_lines = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                table_lines.append(lines[index].strip())
                index += 1
            cells = [row.strip().strip("|").split("|") for row in table_lines]
            cells = [[cell.strip() for cell in row] for row in cells]
            columns = cells[0]
            rows = [row for row in cells[2:] if len(row) == len(columns)]
            if not rows:
                raise ResearchOutputAdapterError(f"{path} contains a Markdown table without data rows")
            table_text = " ".join(cell for row in rows for cell in row)
            citations = [Citation(reference_ids=citation.reference_ids)
                         for citation in _citations_in_text(
                             table_text, numeric_reference_ids=numeric_ids,
                             url_reference_ids=url_ids, path=f"{path}.table",
                         )]
            blocks.append(TableBlock(columns=columns, rows=rows, citations=citations))
            continue

        list_match = _LIST_ITEM.match(line)
        if list_match:
            flush_paragraph()
            ordered = bool(_ORDERED_ITEM.match(line))
            items: list[ListItem] = []
            while index < len(lines):
                item_match = _LIST_ITEM.match(lines[index])
                if not item_match or bool(_ORDERED_ITEM.match(lines[index])) != ordered:
                    break
                item_text = item_match.group(1).strip()
                items.append(ListItem(
                    text=item_text,
                    citations=_citations_in_text(
                        item_text, numeric_reference_ids=numeric_ids, url_reference_ids=url_ids,
                        path=f"{path}.list[{len(items)}]",
                    ),
                ))
                index += 1
            blocks.append(ListBlock(ordered=ordered, items=items))
            continue

        paragraph.append(line)
        index += 1
    flush_paragraph()
    return blocks


def _block_rows(rows: Any, *, numeric_ids: list[str], url_ids: dict[str, str], path: str) -> list[Any]:
    blocks: list[Any] = []
    for index, item in enumerate(rows):
        row_path = f"{path}[{index}]"
        data = _as_mapping(item, row_path)
        kind = data.get("type")
        if kind == "paragraph" and isinstance(data.get("text"), str):
            data["citations"] = list(data.get("citations") or []) + _citations_in_text(
                data["text"], numeric_reference_ids=numeric_ids, url_reference_ids=url_ids, path=row_path,
            )
            blocks.append(_validated_block(ParagraphBlock, data, row_path))
        elif kind == "list":
            items = data.get("items", [])
            normalized_items = []
            for item_index, item_value in enumerate(items):
                if isinstance(item_value, str):
                    item_data = {"text": item_value}
                else:
                    item_data = _as_mapping(item_value, f"{row_path}.items[{item_index}]")
                item_text = item_data.get("text")
                if isinstance(item_text, str):
                    item_data["citations"] = list(item_data.get("citations") or []) + _citations_in_text(
                        item_text, numeric_reference_ids=numeric_ids,
                        url_reference_ids=url_ids, path=f"{row_path}.items[{item_index}]",
                    )
                normalized_items.append(item_data)
            data["items"] = normalized_items
            blocks.append(_validated_block(ListBlock, data, row_path))
        elif isinstance(kind, str) and kind in {"table", "figure", "equation", "code"}:
            block_type = {"table": TableBlock, "figure": FigureBlock,
                          "equation": EquationBlock, "code": CodeBlock}[kind]
            if isinstance(data.get("caption"), str):
                data["citations"] = list(data.get("citations") or []) + _citations_in_text(
                    data["caption"], numeric_reference_ids=numeric_ids,
                    url_reference_ids=url_ids, path=f"{row_path}.caption",
                )
            blocks.append(_validated_block(block_type, data, row_path))
        elif isinstance(kind, str) and kind.strip():
            if kind == "extension":
                blocks.append(_validated_block(ExtensionBlock, data, row_path))
            else:
                blocks.append(_validated_block(ExtensionBlock, {
                    "type": "extension", "extension_type": kind, "data": data,
                    "citations": data.get("citations", []),
                }, row_path))
        else:
            raise ResearchOutputAdapterError(f"{row_path}.type is missing or unsupported")
    return blocks


def _section_from_row(
    row: dict[str, Any], *, numeric_ids: list[str], url_ids: dict[str, str], path: str,
) -> Section:
    title = _clean_text(row.get("title"))
    if title is None:
        raise ResearchOutputAdapterError(f"{path}.title is required")
    if "content_blocks" in row:
        if not isinstance(row["content_blocks"], list):
            raise ResearchOutputAdapterError(f"{path}.content_blocks must be a list")
        blocks = _block_rows(row["content_blocks"], numeric_ids=numeric_ids, url_ids=url_ids,
                             path=f"{path}.content_blocks")
    else:
        text = row.get("content")
        if text is not None and not isinstance(text, str):
            raise ResearchOutputAdapterError(f"{path}.content must be text")
        blocks = _blocks_from_text(text or "", numeric_ids=numeric_ids, url_ids=url_ids,
                                   path=f"{path}.content")
    children_raw = row.get("subsections", [])
    children = [
        _section_from_row(child, numeric_ids=numeric_ids, url_ids=url_ids,
                          path=f"{path}.subsections[{index}]")
        for index, child in enumerate(_as_rows(children_raw, f"{path}.subsections"))
    ]
    section_id = row.get("section_id", row.get("id"))
    data = {"section_id": section_id} if section_id is not None else {}
    data.update({"title": title, "content_blocks": blocks, "subsections": children})
    try:
        return Section.model_validate(data)
    except ValidationError as exc:
        raise _validation_error(exc, path) from exc


def _validation_error(exc: ValidationError, path: str) -> ResearchOutputAdapterError:
    first = exc.errors(include_input=False)[0]
    location = ".".join(str(part) for part in first.get("loc", ()))
    where = f"{path}.{location}" if location else path
    return ResearchOutputAdapterError(f"Document schema validation failed at {where}: {first['msg']}")


def _validated_block(model: type[BaseModel], value: dict[str, Any], path: str) -> Any:
    try:
        return model.model_validate(value)
    except ValidationError as exc:
        raise _validation_error(exc, path) from exc


def research_output_to_document(
    research_output: Mapping[str, Any] | BaseModel | Document,
    *,
    document_id: str | None = None,
    created_at: datetime | str | None = None,
    authors: list[AuthorMetadata | dict[str, Any]] | None = None,
    formatting: FormattingConfig | dict[str, Any] | None = None,
    limits: DocumentLimits | None = None,
) -> Document:
    """Convert the current report/paper result or full research payload to ``Document``.

    No model call is made. The original finding records are copied into
    ``content.research_findings`` so source metadata and excerpts remain available.
    """
    if isinstance(research_output, Document):
        return research_output
    data = _as_mapping(research_output, "research_output")
    artifact: dict[str, Any] | None = None
    output_format = data.get("output_format")
    for key in ("final_paper", "final_report"):
        candidate = data.get(key)
        if isinstance(candidate, BaseModel):
            candidate = candidate.model_dump(mode="json")
        if isinstance(candidate, Mapping) and candidate:
            artifact = dict(candidate)
            if key == "final_paper":
                output_format = "ieee_paper"
            break
    if artifact is None and ("sections" in data or "abstract" in data or "executive_summary" in data):
        artifact = data
    if artifact is None:
        raise ResearchOutputAdapterError("research_output must contain final_report, final_paper, or document sections")

    finding_rows = _as_rows(data.get("research_findings", artifact.get("research_findings", [])),
                            "research_findings")
    reference_rows = _as_rows(artifact.get("references", []), "references")
    if not reference_rows:
        reference_rows = finding_rows

    findings_by_url: dict[str, dict[str, Any]] = {}
    for index, row in enumerate(finding_rows):
        finding_url = _validated_url(row.get("url") or row.get("canonical_url"),
                                     f"research_findings[{index}].url")
        if finding_url:
            findings_by_url.setdefault(finding_url, row)

    references: list[dict[str, Any]] = []
    numeric_reference_ids: list[str] = []
    url_reference_ids: dict[str, str] = {}
    for index, row in enumerate(reference_rows, start=1):
        reference_url = _validated_url(row.get("source_url") or row.get("url"), f"references[{index - 1}].url")
        related = findings_by_url.get(reference_url, {}) if reference_url else {}
        enriched = dict(related)
        enriched.update({key: value for key, value in row.items() if value is not None and value != ""})
        if reference_url:
            enriched["url"] = reference_url
        reference_id = row.get("reference_id") or f"ref-{index:04d}"
        reference, url = _reference_from_row(enriched, reference_id, f"references[{index - 1}]")
        references.append(reference)
        numeric_reference_ids.append(reference["reference_id"])
        if url is not None:
            url_reference_ids.setdefault(url, reference["reference_id"])

    sections_raw = artifact.get("sections", [])
    sections_rows = _as_rows(sections_raw, "sections")
    sections = [
        _section_from_row(row, numeric_ids=numeric_reference_ids, url_ids=url_reference_ids,
                          path=f"sections[{index}]")
        for index, row in enumerate(sections_rows)
    ]
    conclusion = _clean_text(artifact.get("conclusion"))
    if conclusion and not any("conclusion" in section.title.casefold() for section in sections):
        sections.append(Section(
            title="Conclusion",
            content_blocks=_blocks_from_text(conclusion, numeric_ids=numeric_reference_ids,
                                             url_ids=url_reference_ids, path="conclusion"),
        ))
    if not sections:
        executive_summary = _clean_text(artifact.get("executive_summary"))
        if executive_summary:
            sections = [Section(
                title="Research summary",
                content_blocks=_blocks_from_text(executive_summary, numeric_ids=numeric_reference_ids,
                                                 url_ids=url_reference_ids, path="executive_summary"),
            )]
    if not sections:
        raise ResearchOutputAdapterError("research output has no non-empty sections to convert")

    abstract_text = _clean_text(artifact.get("abstract")) or _clean_text(artifact.get("executive_summary"))
    abstract = ([ _paragraph(abstract_text, numeric_ids=numeric_reference_ids,
                             url_ids=url_reference_ids, path="abstract") ] if abstract_text else [])
    appendices_raw = _as_rows(artifact.get("appendices", []), "appendices")
    appendices: list[Appendix] = []
    for index, row in enumerate(appendices_raw):
        path = f"appendices[{index}]"
        title = _clean_text(row.get("title"))
        if title is None:
            raise ResearchOutputAdapterError(f"{path}.title is required")
        if "content_blocks" in row:
            if not isinstance(row["content_blocks"], list):
                raise ResearchOutputAdapterError(f"{path}.content_blocks must be a list")
            blocks = _block_rows(row["content_blocks"], numeric_ids=numeric_reference_ids,
                                 url_ids=url_reference_ids, path=f"{path}.content_blocks")
        else:
            text = row.get("content", "")
            if not isinstance(text, str):
                raise ResearchOutputAdapterError(f"{path}.content must be text")
            blocks = _blocks_from_text(text, numeric_ids=numeric_reference_ids,
                                       url_ids=url_reference_ids, path=f"{path}.content")
        children = [
            _section_from_row(child, numeric_ids=numeric_reference_ids, url_ids=url_reference_ids,
                              path=f"{path}.subsections[{child_index}]")
            for child_index, child in enumerate(_as_rows(row.get("subsections", []), f"{path}.subsections"))
        ]
        appendix_data = {"appendix_id": row.get("appendix_id") or row.get("id") or f"appendix-{index + 1}",
                         "title": title, "content_blocks": blocks, "subsections": children}
        try:
            appendices.append(Appendix.model_validate(appendix_data))
        except ValidationError as exc:
            raise _validation_error(exc, path) from exc

    structured_findings: list[ResearchFinding] = []
    for index, row in enumerate(finding_rows):
        path = f"research_findings[{index}]"
        url = _validated_url(row.get("url") or row.get("canonical_url"), f"{path}.url")
        reference_id = url_reference_ids.get(url) if url else None
        finding = {
            "finding_id": row.get("finding_id") or f"finding-{index + 1:04d}",
            "reference_id": reference_id,
            "title": _clean_text(row.get("title")),
            "source_url": url,
            "text": _clean_text(row.get("content")) or _clean_text(row.get("tavily_content")) or "",
            "source_data": row,
        }
        try:
            structured_findings.append(ResearchFinding.model_validate(finding))
        except ValidationError as exc:
            raise _validation_error(exc, path) from exc

    metadata_raw = data.get("metadata")
    metadata = _as_mapping(metadata_raw, "metadata") if metadata_raw is not None else {}
    title = (_clean_text(metadata.get("title")) or _clean_text(artifact.get("title"))
             or _clean_text(data.get("user_query")) or _clean_text(data.get("topic"))
             or "Research document")
    subtitle = _clean_text(metadata.get("subtitle"))
    doc_type = (_clean_text(metadata.get("document_type")) or _clean_text(artifact.get("document_type"))
                or ("research_paper" if output_format == "ieee_paper" else "research_report"))
    language = _clean_text(metadata.get("language")) or _clean_text(data.get("language")) or "und"
    keywords = artifact.get("keywords", metadata.get("keywords", [])) or []
    if not isinstance(keywords, list):
        raise ResearchOutputAdapterError("keywords must be a list")
    stamp = created_at or metadata.get("created_at") or data.get("research_started_at")
    if stamp is None:
        stamp = datetime.now(timezone.utc)
    metadata_data = {
        "document_id": document_id or metadata.get("document_id") or _new_document_id(),
        "title": title,
        "subtitle": subtitle,
        "document_type": doc_type,
        "language": language,
        "keywords": keywords,
        "created_at": stamp,
        "schema_version": metadata.get("schema_version", "1.0"),
    }

    author_rows: Any = authors if authors is not None else data.get("authors")
    if author_rows is None:
        details = data.get("paper_details", artifact.get("paper_details", {}))
        details = details if isinstance(details, Mapping) else {}
        name = _clean_text(details.get("author_name"))
        if name:
            affiliation = ", ".join(filter(None, (
                _clean_text(details.get("department")), _clean_text(details.get("institution")),
            ))) or None
            author_rows = [{"name": name, "affiliation": affiliation}]
        else:
            author_rows = []
    if isinstance(author_rows, list) and all(isinstance(author, AuthorMetadata) for author in author_rows):
        normalized_authors = author_rows
    else:
        normalized_authors = _author_rows(author_rows, "authors")

    try:
        content = DocumentContent(
            abstract=abstract,
            sections=sections,
            references=[Reference.model_validate(row) for row in references],
            appendices=appendices,
            research_findings=structured_findings,
        )
    except ValidationError as exc:
        raise _validation_error(exc, "research_output.content") from exc
    formatting_value = formatting or data.get("formatting") or artifact.get("formatting") or {}
    try:
        document_data = {
            "metadata": metadata_data,
            "authors": normalized_authors,
            "content": content,
            "formatting": formatting_value,
        }
        context = {"document_limits": limits} if limits is not None else None
        return Document.model_validate(document_data, context=context)
    except ValidationError as exc:
        raise _validation_error(exc, "research_output") from exc


def _new_document_id() -> str:
    from uuid import uuid4
    return str(uuid4())

