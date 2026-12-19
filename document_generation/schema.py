"""Validated, renderer-independent document schema (Pydantic v2)."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Annotated, Any, Literal, TypeAlias
from uuid import uuid4

from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    ValidationInfo,
    field_validator,
    model_validator,
)


class SchemaModel(BaseModel):
    """Common policy: reject unknown fields and trim surrounding text whitespace."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, validate_assignment=True)


Identifier: TypeAlias = Annotated[
    str,
    StringConstraints(strict=True, min_length=1, max_length=80,
                      pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$"),
]
LanguageTag: TypeAlias = Annotated[
    str,
    StringConstraints(strict=True, min_length=2, max_length=35,
                      pattern=r"^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*$"),
]
PageSize: TypeAlias = Literal["A3", "A4", "A5", "Letter", "Legal"]
Orientation: TypeAlias = Literal["portrait", "landscape"]
ReferenceType: TypeAlias = Literal[
    "journal_article", "conference_paper", "book", "book_chapter", "report",
    "thesis", "web", "dataset", "other",
]
SchemaVersion: TypeAlias = Annotated[
    str,
    StringConstraints(strict=True, min_length=3, max_length=12, pattern=r"^\d+\.\d+(?:\.\d+)?$"),
]


def _new_id() -> str:
    return str(uuid4())


def _reject_url_credentials(value: AnyHttpUrl | None) -> AnyHttpUrl | None:
    if value is not None and (value.username is not None or value.password is not None):
        raise ValueError("URLs must not contain embedded credentials")
    return value


class AuthorMetadata(SchemaModel):
    """Author identity and affiliation; unknown values stay absent."""

    name: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=160)]
    affiliation: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=240)] | None = None
    email: Annotated[str, StringConstraints(strict=True, min_length=3, max_length=254)] | None = None
    orcid: Annotated[str, StringConstraints(strict=True, min_length=19, max_length=19)] | None = None

    @field_validator("email")
    @classmethod
    def validate_email_shape(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            raise ValueError("email must be a valid address")
        return value

    @field_validator("orcid")
    @classmethod
    def validate_orcid_shape(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(r"\d{4}-\d{4}-\d{4}-\d{3}[\dX]", value):
            raise ValueError("orcid must use the 0000-0000-0000-0000 format")
        return value


class DocumentMetadata(SchemaModel):
    """Stable document identity and descriptive metadata."""

    document_id: Identifier = Field(default_factory=_new_id)
    title: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=300)]
    subtitle: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=500)] | None = None
    document_type: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=80)]
    language: LanguageTag = "und"
    keywords: list[Annotated[str, StringConstraints(strict=True, min_length=1, max_length=80)]] = Field(
        default_factory=list, max_length=30,
    )
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    schema_version: SchemaVersion = "1.0"

    @field_validator("keywords")
    @classmethod
    def keywords_are_unique(cls, values: list[str]) -> list[str]:
        if len({value.casefold() for value in values}) != len(values):
            raise ValueError("keywords must be unique")
        return values

    @field_validator("created_at")
    @classmethod
    def timestamp_has_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("created_at must include a timezone")
        return value


class Citation(SchemaModel):
    """One in-text citation, linked to one or more document reference IDs."""

    reference_ids: list[Identifier] = Field(min_length=1, max_length=32)
    locator: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=160)] | None = None
    start_offset: int | None = Field(default=None, strict=True, ge=0)
    end_offset: int | None = Field(default=None, strict=True, ge=1)

    @field_validator("reference_ids")
    @classmethod
    def citation_ids_are_unique(cls, values: list[str]) -> list[str]:
        if len(set(values)) != len(values):
            raise ValueError("reference_ids in one citation must be unique")
        return values

    @model_validator(mode="after")
    def offsets_are_consistent(self) -> "Citation":
        if (self.start_offset is None) != (self.end_offset is None):
            raise ValueError("start_offset and end_offset must be provided together")
        if self.start_offset is not None and self.end_offset is not None:
            if self.end_offset <= self.start_offset:
                raise ValueError("end_offset must be greater than start_offset")
        return self


class Reference(SchemaModel):
    """Bibliographic metadata. Missing fields remain optional rather than invented."""

    reference_id: Identifier
    reference_type: ReferenceType = "other"
    title: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=500)] | None = None
    authors: list[AuthorMetadata] = Field(default_factory=list, max_length=100)
    publication_year: int | None = Field(default=None, strict=True, ge=1, le=9999)
    publisher_or_journal: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=300)] | None = None
    doi: Annotated[str, StringConstraints(strict=True, min_length=5, max_length=200)] | None = None
    source_url: AnyHttpUrl | None = None

    @field_validator("source_url")
    @classmethod
    def source_url_has_no_credentials(cls, value: AnyHttpUrl | None) -> AnyHttpUrl | None:
        return _reject_url_credentials(value)

    @field_validator("doi")
    @classmethod
    def validate_doi_shape(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(r"(?:https?://doi\.org/)?10\.\d{4,9}/\S+", value, re.I):
            raise ValueError("doi must be a DOI identifier such as 10.1000/example")
        return value


class _CitationCarrier(SchemaModel):
    citations: list[Citation] = Field(default_factory=list, max_length=500)


class _CrossReferenceCarrier(_CitationCarrier):
    figure_refs: list[Identifier] = Field(default_factory=list, max_length=100)
    table_refs: list[Identifier] = Field(default_factory=list, max_length=100)

    @field_validator("figure_refs", "table_refs")
    @classmethod
    def cross_references_are_unique(cls, values: list[str]) -> list[str]:
        if len(values) != len(set(values)):
            raise ValueError("cross-reference IDs must be unique within a content block")
        return values


class ParagraphBlock(_CrossReferenceCarrier):
    type: Literal["paragraph"] = "paragraph"
    text: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=200_000)]

    @model_validator(mode="after")
    def citation_offsets_fit_text(self) -> "ParagraphBlock":
        for citation in self.citations:
            if citation.end_offset is not None and citation.end_offset > len(self.text):
                raise ValueError("citation end_offset exceeds paragraph text length")
        return self


class ListItem(_CrossReferenceCarrier):
    text: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=20_000)]

    @model_validator(mode="after")
    def citation_offsets_fit_text(self) -> "ListItem":
        for citation in self.citations:
            if citation.end_offset is not None and citation.end_offset > len(self.text):
                raise ValueError("citation end_offset exceeds list item text length")
        return self


class ListBlock(SchemaModel):
    type: Literal["list"] = "list"
    ordered: bool = Field(default=False, strict=True)
    items: list[ListItem] = Field(min_length=1, max_length=1000)


class TableBlock(_CitationCarrier):
    type: Literal["table"] = "table"
    table_id: Identifier = Field(default_factory=_new_id)
    caption: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=1000)] | None = None
    columns: list[Annotated[str, StringConstraints(strict=True, min_length=1, max_length=200)]] = Field(
        min_length=1, max_length=100,
    )
    rows: list[list[Annotated[str, StringConstraints(strict=True, max_length=20_000)]]] = Field(
        min_length=1, max_length=10_000,
    )

    @field_validator("columns")
    @classmethod
    def column_names_are_unique(cls, values: list[str]) -> list[str]:
        if len({value.casefold() for value in values}) != len(values):
            raise ValueError("table column names must be unique")
        return values

    @model_validator(mode="after")
    def rows_match_columns(self) -> "TableBlock":
        width = len(self.columns)
        for index, row in enumerate(self.rows, start=1):
            if len(row) != width:
                raise ValueError(f"table row {index} has {len(row)} cells; expected {width}")
        return self


class FigureBlock(_CitationCarrier):
    type: Literal["figure"] = "figure"
    figure_id: Identifier = Field(default_factory=_new_id)
    caption: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=2000)]
    alt_text: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=2000)] | None = None
    asset_ref: Identifier | None = None
    source_url: AnyHttpUrl | None = None

    @field_validator("source_url")
    @classmethod
    def source_url_has_no_credentials(cls, value: AnyHttpUrl | None) -> AnyHttpUrl | None:
        return _reject_url_credentials(value)

    @model_validator(mode="after")
    def figure_has_a_resource(self) -> "FigureBlock":
        if self.asset_ref is None and self.source_url is None:
            raise ValueError("a figure needs an asset_ref or source_url")
        return self


class EquationBlock(_CitationCarrier):
    type: Literal["equation"] = "equation"
    equation: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=20_000)]
    label: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=80)] | None = None
    display: Literal["inline", "block"] = "block"


class CodeBlock(SchemaModel):
    type: Literal["code"] = "code"
    code: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=100_000)]
    language: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=40)] | None = None


class ExtensionBlock(_CitationCarrier):
    """JSON-safe payload for content types owned by future document modules."""

    type: Literal["extension"] = "extension"
    extension_type: Identifier
    data: JsonValue


ContentBlock: TypeAlias = Annotated[
    ParagraphBlock | ListBlock | TableBlock | FigureBlock | EquationBlock | CodeBlock | ExtensionBlock,
    Field(discriminator="type"),
]


class Section(SchemaModel):
    """A generic section with recursively nested subsections."""

    section_id: Identifier = Field(default_factory=_new_id)
    title: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=300)]
    content_blocks: list[ContentBlock] = Field(default_factory=list, max_length=2000)
    subsections: list["Section"] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def section_has_content_or_subsections(self) -> "Section":
        if not self.content_blocks and not self.subsections:
            raise ValueError("a section must contain content_blocks or subsections")
        return self


class Appendix(SchemaModel):
    appendix_id: Identifier = Field(default_factory=_new_id)
    title: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=300)]
    content_blocks: list[ContentBlock] = Field(default_factory=list, max_length=2000)
    subsections: list[Section] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def appendix_has_content(self) -> "Appendix":
        if not self.content_blocks and not self.subsections:
            raise ValueError("an appendix must contain content_blocks or subsections")
        return self


class ResearchFinding(SchemaModel):
    """Original research evidence preserved by the adapter, including its raw record."""

    finding_id: Identifier
    reference_id: Identifier | None = None
    title: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=500)] | None = None
    source_url: AnyHttpUrl | None = None
    text: Annotated[str, StringConstraints(strict=True, max_length=200_000)] = ""
    source_data: dict[str, JsonValue] = Field(default_factory=dict)

    @field_validator("source_url")
    @classmethod
    def source_url_has_no_credentials(cls, value: AnyHttpUrl | None) -> AnyHttpUrl | None:
        return _reject_url_credentials(value)


class DocumentContent(SchemaModel):
    """Authored content and source records, independent from visual formatting."""

    abstract: list[ParagraphBlock] = Field(default_factory=list, max_length=100)
    sections: list[Section] = Field(min_length=1, max_length=500)
    references: list[Reference] = Field(default_factory=list, max_length=2000)
    appendices: list[Appendix] = Field(default_factory=list, max_length=100)
    research_findings: list[ResearchFinding] = Field(default_factory=list, max_length=5000)


class PageMargins(SchemaModel):
    """Page margins measured in points."""

    top_pt: float = Field(default=54.0, strict=True, ge=0, le=288)
    right_pt: float = Field(default=54.0, strict=True, ge=0, le=288)
    bottom_pt: float = Field(default=54.0, strict=True, ge=0, le=288)
    left_pt: float = Field(default=54.0, strict=True, ge=0, le=288)


class PageNumbering(SchemaModel):
    enabled: bool = Field(default=True, strict=True)
    position: Literal[
        "top-left", "top-center", "top-right", "bottom-left", "bottom-center", "bottom-right",
    ] = "bottom-center"
    start_at: int = Field(default=1, strict=True, ge=1, le=9999)


class HeaderFooterConfig(SchemaModel):
    enabled: bool = Field(default=False, strict=True)
    left: Annotated[str, StringConstraints(strict=True, max_length=300)] = ""
    center: Annotated[str, StringConstraints(strict=True, max_length=300)] = ""
    right: Annotated[str, StringConstraints(strict=True, max_length=300)] = ""


class FormattingOverrides(SchemaModel):
    """Sparse template overrides. Supplied nested objects replace the whole field."""

    template_id: Identifier | None = None
    page_size: PageSize | None = None
    orientation: Orientation | None = None
    columns: Literal[1, 2, 3] | None = None
    font_family: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=100)] | None = None
    font_size_pt: float | None = Field(default=None, strict=True, gt=4, le=72)
    line_spacing: float | None = Field(default=None, strict=True, gt=0.5, le=3)
    margins: PageMargins | None = None
    citation_style: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=80)] | None = None
    page_numbering: PageNumbering | None = None
    header: HeaderFooterConfig | None = None
    footer: HeaderFooterConfig | None = None

    @model_validator(mode="after")
    def supplied_overrides_must_have_values(self) -> "FormattingOverrides":
        for name in self.model_fields_set:
            if getattr(self, name) is None:
                raise ValueError(f"formatting override '{name}' cannot be null")
        return self


class FormattingConfig(SchemaModel):
    """Renderer-neutral page and typography settings."""

    template_id: Identifier = "generic"
    page_size: PageSize = "A4"
    orientation: Orientation = "portrait"
    columns: Literal[1, 2, 3] = 1
    font_family: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=100)] = "Times New Roman"
    font_size_pt: float = Field(default=10.0, strict=True, gt=4, le=72)
    line_spacing: float = Field(default=1.0, strict=True, gt=0.5, le=3)
    margins: PageMargins = Field(default_factory=PageMargins)
    citation_style: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=80)] = "ieee_numeric"
    page_numbering: PageNumbering = Field(default_factory=PageNumbering)
    header: HeaderFooterConfig = Field(default_factory=HeaderFooterConfig)
    footer: HeaderFooterConfig = Field(default_factory=HeaderFooterConfig)

    def apply_template_overrides(self, overrides: FormattingOverrides) -> "FormattingConfig":
        """Return a validated config with explicitly supplied top-level fields replaced."""
        values = self.model_dump(mode="python")
        values.update(overrides.model_dump(mode="python", exclude_unset=True))
        return FormattingConfig.model_validate(values)


class DocumentLimits(SchemaModel):
    """Configurable structural safety limits used during document validation."""

    max_document_chars: int = Field(default=1_000_000, strict=True, ge=1, le=20_000_000)
    max_section_depth: int = Field(default=8, strict=True, ge=1, le=32)
    max_content_blocks: int = Field(default=5000, strict=True, ge=1, le=100_000)
    max_references: int = Field(default=2000, strict=True, ge=0, le=20_000)
    max_json_nesting: int = Field(default=64, strict=True, ge=8, le=128)


def _measure_content(value: Any, *, depth: int, limits: DocumentLimits, totals: dict[str, int]) -> None:
    if depth > limits.max_json_nesting:
        raise ValueError(f"document content exceeds maximum JSON nesting ({limits.max_json_nesting})")
    if isinstance(value, str):
        totals["chars"] += len(value)
        if totals["chars"] > limits.max_document_chars:
            raise ValueError(f"document content exceeds maximum size ({limits.max_document_chars} characters)")
    elif isinstance(value, dict):
        for child in value.values():
            _measure_content(child, depth=depth + 1, limits=limits, totals=totals)
    elif isinstance(value, list):
        for child in value:
            _measure_content(child, depth=depth + 1, limits=limits, totals=totals)


def _section_depth(sections: Any, *, depth: int, limits: DocumentLimits) -> int:
    if not isinstance(sections, list):
        return 0
    if sections and depth > limits.max_section_depth:
        raise ValueError(f"section nesting exceeds maximum depth ({limits.max_section_depth})")
    count = 0
    for section in sections:
        if not isinstance(section, dict):
            continue
        blocks = section.get("content_blocks", [])
        if isinstance(blocks, list):
            count += len(blocks)
        count += _section_depth(section.get("subsections", []), depth=depth + 1, limits=limits)
    return count


class Document(SchemaModel):
    """Complete structured document suitable for JSON, LangGraph, or future renderers."""

    metadata: DocumentMetadata
    authors: list[AuthorMetadata] = Field(default_factory=list, max_length=100)
    content: DocumentContent
    formatting: FormattingConfig = Field(default_factory=FormattingConfig)

    @model_validator(mode="before")
    @classmethod
    def enforce_document_limits(cls, value: Any, info: ValidationInfo) -> Any:
        if not isinstance(value, dict):
            return value
        content_value = value.get("content")
        if isinstance(content_value, BaseModel):
            content_value = content_value.model_dump(mode="python")
        if not isinstance(content_value, dict):
            return value
        context = info.context if isinstance(info.context, dict) else {}
        configured = context.get("document_limits", context.get("limits"))
        if configured is None:
            limits = DocumentLimits()
        elif isinstance(configured, DocumentLimits):
            limits = configured
        else:
            limits = DocumentLimits.model_validate(configured)
        content = content_value
        raw_references = content.get("references", [])
        if isinstance(raw_references, list) and len(raw_references) > limits.max_references:
            raise ValueError(f"document exceeds maximum reference count ({limits.max_references})")
        totals = {"chars": 0}
        _measure_content(content, depth=0, limits=limits, totals=totals)
        sections = content.get("sections", [])
        blocks = _section_depth(sections, depth=1, limits=limits)
        for appendix in content.get("appendices", []) if isinstance(content.get("appendices", []), list) else []:
            if isinstance(appendix, dict):
                appendix_blocks = appendix.get("content_blocks", [])
                if isinstance(appendix_blocks, list):
                    blocks += len(appendix_blocks)
                blocks += _section_depth(appendix.get("subsections", []), depth=1, limits=limits)
        abstract = content.get("abstract", [])
        if isinstance(abstract, list):
            blocks += len(abstract)
        if blocks > limits.max_content_blocks:
            raise ValueError(f"document exceeds maximum content block count ({limits.max_content_blocks})")
        return value

    @model_validator(mode="after")
    def validate_document_references(self) -> "Document":
        reference_ids = [reference.reference_id for reference in self.content.references]
        _require_unique(reference_ids, "reference IDs")
        reference_set = set(reference_ids)

        figure_ids: list[str] = []
        table_ids: list[str] = []
        section_ids: list[str] = []
        appendix_ids: list[str] = []
        for section in _iter_sections(self.content.sections):
            section_ids.append(section.section_id)
            for block in section.content_blocks:
                _collect_block_ids(block, figure_ids, table_ids)
        for appendix in self.content.appendices:
            appendix_ids.append(appendix.appendix_id)
            for block in appendix.content_blocks:
                _collect_block_ids(block, figure_ids, table_ids)
            for section in _iter_sections(appendix.subsections):
                section_ids.append(section.section_id)
                for block in section.content_blocks:
                    _collect_block_ids(block, figure_ids, table_ids)
        _require_unique(section_ids, "section IDs")
        _require_unique(appendix_ids, "appendix IDs")
        _require_unique(figure_ids, "figure IDs")
        _require_unique(table_ids, "table IDs")

        figure_set, table_set = set(figure_ids), set(table_ids)
        for finding in self.content.research_findings:
            if finding.reference_id is not None and finding.reference_id not in reference_set:
                raise ValueError(f"research finding '{finding.finding_id}' refers to unknown reference ID '{finding.reference_id}'")

        for block in _iter_all_blocks(self.content):
            for citation in _block_citations(block):
                missing = [identifier for identifier in citation.reference_ids if identifier not in reference_set]
                if missing:
                    raise ValueError(f"citation refers to unknown reference ID(s): {', '.join(missing)}")
            cross_refs = block.items if isinstance(block, ListBlock) else [block]
            for item in cross_refs:
                if not isinstance(item, (ParagraphBlock, ListItem)):
                    continue
                missing_figures = [identifier for identifier in item.figure_refs if identifier not in figure_set]
                missing_tables = [identifier for identifier in item.table_refs if identifier not in table_set]
                if missing_figures:
                    raise ValueError(f"content refers to unknown figure ID(s): {', '.join(missing_figures)}")
                if missing_tables:
                    raise ValueError(f"content refers to unknown table ID(s): {', '.join(missing_tables)}")
        return self


def _require_unique(values: list[str], label: str) -> None:
    if len(values) != len(set(values)):
        raise ValueError(f"{label} must be unique")


def _iter_sections(sections: list[Section]):
    for section in sections:
        yield section
        yield from _iter_sections(section.subsections)


def _collect_block_ids(block: ContentBlock, figures: list[str], tables: list[str]) -> None:
    if isinstance(block, FigureBlock):
        figures.append(block.figure_id)
    elif isinstance(block, TableBlock):
        tables.append(block.table_id)


def _block_citations(block: Any) -> list[Citation]:
    if isinstance(block, ListBlock):
        return [citation for item in block.items for citation in item.citations]
    return getattr(block, "citations", [])


def _iter_all_blocks(content: DocumentContent):
    yield from content.abstract
    for section in _iter_sections(content.sections):
        for block in section.content_blocks:
            yield block
    for appendix in content.appendices:
        yield from appendix.content_blocks
        for section in _iter_sections(appendix.subsections):
            yield from section.content_blocks

