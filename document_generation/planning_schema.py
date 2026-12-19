"""Structured, content-preserving plan produced before document rendering."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from document_generation.schema import Identifier


class PlanningModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, validate_assignment=True)


class OutlineSection(PlanningModel):
    """One ordered outline node, either an existing section or a proposed subsection."""

    outline_id: Identifier
    title: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=300)]
    order: int = Field(strict=True, ge=1, le=5000)
    parent_outline_id: Identifier | None = None
    existing_section_id: Identifier | None = None
    planning_note: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, max_length=1000)] | None = None


class ContentBlockMapping(PlanningModel):
    """Reference an existing block without copying or rewriting its content."""

    block_id: Identifier
    source_location: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=500)]
    placement: Literal["preserve", "reassign"] = "preserve"
    target_outline_id: Identifier | None = None
    planning_note: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, max_length=1000)] | None = None

    @model_validator(mode="after")
    def placement_has_consistent_target(self) -> "ContentBlockMapping":
        if (self.placement == "preserve") != (self.target_outline_id is None):
            raise ValueError("preserve mappings have no target; reassign mappings require a target outline ID")
        return self


class FigurePlacement(PlanningModel):
    figure_id: Identifier
    target_outline_id: Identifier
    order: int = Field(strict=True, ge=1, le=5000)
    placement_note: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=500)]


class TablePlacement(PlanningModel):
    table_id: Identifier
    target_outline_id: Identifier
    order: int = Field(strict=True, ge=1, le=5000)
    placement_note: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=500)]


class CitationPlacement(PlanningModel):
    reference_ids: list[Identifier] = Field(min_length=1, max_length=100)
    target_outline_id: Identifier | None = None
    block_id: Identifier | None = None
    placement_note: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=500)]

    @model_validator(mode="after")
    def require_one_target(self) -> "CitationPlacement":
        if (self.target_outline_id is None) == (self.block_id is None):
            raise ValueError("citation placement must identify exactly one outline or content block target")
        if len(set(self.reference_ids)) != len(self.reference_ids):
            raise ValueError("reference IDs in one citation placement must be unique")
        return self


class AppendixSubsection(PlanningModel):
    section_id: Identifier
    title: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=300)]
    order: int = Field(strict=True, ge=1, le=200)
    parent_section_id: Identifier | None = None


class AppendixPlan(PlanningModel):
    appendix_id: Identifier
    order: int = Field(strict=True, ge=1, le=2000)
    subsections: list[AppendixSubsection] = Field(default_factory=list, max_length=200)
    organization_note: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, max_length=1000)] | None = None

    @model_validator(mode="after")
    def subsection_outline_is_consistent(self) -> "AppendixPlan":
        ids = [item.section_id for item in self.subsections]
        if len(set(ids)) != len(ids):
            raise ValueError("appendix subsection IDs must be unique")
        by_id = {item.section_id: item for item in self.subsections}
        sibling_orders: set[tuple[str | None, int]] = set()
        for item in self.subsections:
            if item.parent_section_id is not None and item.parent_section_id not in by_id:
                raise ValueError("appendix subsection parent must be an existing subsection of this appendix")
            order_key = (item.parent_section_id, item.order)
            if order_key in sibling_orders:
                raise ValueError("appendix subsection order must be unique among siblings")
            sibling_orders.add(order_key)
        for item in self.subsections:
            visited: set[str] = set()
            current: AppendixSubsection | None = item
            while current is not None:
                if current.section_id in visited:
                    raise ValueError("appendix subsection hierarchy must not contain cycles")
                visited.add(current.section_id)
                current = by_id.get(current.parent_section_id) if current.parent_section_id else None
        return self


class PageBudget(PlanningModel):
    minimum_pages: int | None = Field(default=None, strict=True, ge=1, le=1000)
    target_pages: int | None = Field(default=None, strict=True, ge=1, le=1000)
    maximum_pages: int | None = Field(default=None, strict=True, ge=1, le=1000)
    is_estimate: Literal[True] = True

    @model_validator(mode="after")
    def page_bounds_are_ordered(self) -> "PageBudget":
        if self.minimum_pages is None and self.target_pages is None and self.maximum_pages is None:
            raise ValueError("a page budget must specify at least one page count")
        if self.minimum_pages is not None and self.target_pages is not None and self.target_pages < self.minimum_pages:
            raise ValueError("target_pages must be at least minimum_pages")
        if self.target_pages is not None and self.maximum_pages is not None and self.maximum_pages < self.target_pages:
            raise ValueError("maximum_pages must be at least target_pages")
        if self.minimum_pages is not None and self.maximum_pages is not None and self.maximum_pages < self.minimum_pages:
            raise ValueError("maximum_pages must be at least minimum_pages")
        return self


class PlanningWarning(PlanningModel):
    code: Identifier
    severity: Literal["info", "warning", "blocking"] = "warning"
    message: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=1000)]
    related_ids: list[Identifier] = Field(default_factory=list, max_length=100)


class DocumentPlan(PlanningModel):
    """A structural plan; research text and findings remain in the source Document."""

    document_id: Identifier
    selected_skill_id: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=64)]
    selected_template_id: Identifier
    objective: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=2000)]
    target_audience: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=1000)]
    outline: list[OutlineSection] = Field(min_length=1, max_length=1000)
    content_block_mappings: list[ContentBlockMapping] = Field(default_factory=list, max_length=5000)
    figure_placements: list[FigurePlacement] = Field(default_factory=list, max_length=1000)
    table_placements: list[TablePlacement] = Field(default_factory=list, max_length=1000)
    citation_placements: list[CitationPlacement] = Field(default_factory=list, max_length=2000)
    appendix_organization: list[AppendixPlan] = Field(default_factory=list, max_length=100)
    page_budget: PageBudget | None = None
    warnings: list[PlanningWarning] = Field(default_factory=list, max_length=500)

    @field_validator("selected_skill_id")
    @classmethod
    def skill_id_uses_agent_skills_name_format(cls, value: str) -> str:
        parts = value.split("-")
        if (
            not 1 <= len(value) <= 64
            or any(not part for part in parts)
            or any(not (char.isdigit() or (char.isalpha() and char.islower())) for part in parts for char in part)
        ):
            raise ValueError("selected_skill_id must use the Agent Skills lowercase name format")
        return value

    @model_validator(mode="after")
    def outline_references_are_consistent(self) -> "DocumentPlan":
        ids = [item.outline_id for item in self.outline]
        if len(ids) != len(set(ids)):
            raise ValueError("outline IDs must be unique")
        by_id = {item.outline_id: item for item in self.outline}
        sibling_orders: set[tuple[str | None, int]] = set()
        for item in self.outline:
            if item.parent_outline_id is not None:
                if item.parent_outline_id not in by_id:
                    raise ValueError(f"outline parent {item.parent_outline_id!r} does not exist")
                if item.parent_outline_id == item.outline_id:
                    raise ValueError("outline section cannot be its own parent")
            order_key = (item.parent_outline_id, item.order)
            if order_key in sibling_orders:
                raise ValueError("outline order must be unique among siblings")
            sibling_orders.add(order_key)

        for item in self.outline:
            visited: set[str] = set()
            current: OutlineSection | None = item
            while current is not None:
                if current.outline_id in visited:
                    raise ValueError("outline hierarchy must not contain cycles")
                visited.add(current.outline_id)
                current = by_id.get(current.parent_outline_id) if current.parent_outline_id else None
        if len({mapping.block_id for mapping in self.content_block_mappings}) != len(self.content_block_mappings):
            raise ValueError("each content block may be mapped only once")
        if len({item.figure_id for item in self.figure_placements}) != len(self.figure_placements):
            raise ValueError("each figure may have only one placement suggestion")
        if len({item.table_id for item in self.table_placements}) != len(self.table_placements):
            raise ValueError("each table may have only one placement suggestion")
        if len({item.order for item in self.appendix_organization}) != len(self.appendix_organization):
            raise ValueError("appendix order must be unique")
        return self


__all__ = [
    "AppendixPlan", "AppendixSubsection", "CitationPlacement", "ContentBlockMapping", "DocumentPlan", "FigurePlacement",
    "OutlineSection", "PageBudget", "PlanningWarning", "TablePlacement",
]
