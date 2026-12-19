"""Validated metadata contract shared with Module 05's planning agent."""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from document_generation.schema import FormattingConfig, Identifier


class TemplateFormatting(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    page_size: Literal["A3", "A4", "A5", "Letter", "Legal"] = "A4"
    orientation: Literal["portrait", "landscape"] = "portrait"
    columns: int = Field(default=1, strict=True, ge=1, le=3)
    font_family: str = "Times New Roman"
    font_size_pt: float = Field(default=10, gt=4, le=72)
    line_spacing: float = Field(default=1, gt=0.5, le=3)
    citation_style: str = "ieee_numeric"
    page_limit: int | None = Field(default=None, ge=1, le=1000)

    def as_document_formatting(self, template_id: str) -> FormattingConfig:
        values = self.model_dump(exclude={"page_limit"})
        values["template_id"] = template_id
        return FormattingConfig.model_validate(values)


class TemplateMetadata(BaseModel):
    """Public planner-facing template contract plus renderer-owned identifiers."""
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    template_id: Identifier
    template_version: Annotated[str, StringConstraints(strict=True, pattern=r"^\d+\.\d+(?:\.\d+)?$")] = "1.0"
    name: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=120)]
    description: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=500)]
    compatible_document_types: tuple[Annotated[str, StringConstraints(strict=True, min_length=1, max_length=80, pattern=r"^[a-z][a-z0-9_-]*$")], ...] = Field(min_length=1, max_length=30)
    compatible_skill_ids: tuple[Identifier, ...] = Field(min_length=1, max_length=30)
    required_sections: tuple[Annotated[str, StringConstraints(strict=True, min_length=1, max_length=100)], ...] = Field(default_factory=tuple, max_length=100)
    section_order: tuple[Annotated[str, StringConstraints(strict=True, min_length=1, max_length=100)], ...] = Field(default_factory=tuple, max_length=100)
    citation_style: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=80)] = "ieee_numeric"
    page_limit: int | None = Field(default=None, ge=1, le=1000)
    formatting: TemplateFormatting = Field(default_factory=TemplateFormatting)
    supported_content_types: tuple[Identifier, ...] = Field(default=(
        "paragraph", "list", "table", "figure", "equation", "code",
    ), max_length=20)
    template_file: Annotated[str, StringConstraints(strict=True, pattern=r"^[a-z0-9-]+\.tex\.j2$")]

    @field_validator("compatible_document_types", "compatible_skill_ids", "required_sections", "section_order", "supported_content_types")
    @classmethod
    def unique_entries(cls, items: tuple[str, ...]) -> tuple[str, ...]:
        if len({item.casefold() for item in items}) != len(items):
            raise ValueError("template metadata entries must be unique")
        return items

    @model_validator(mode="after")
    def formatting_is_valid(self) -> "TemplateMetadata":
        resolved = self.formatting.as_document_formatting(self.template_id)
        if resolved.citation_style != self.citation_style:
            raise ValueError("template citation_style must agree with formatting.citation_style")
        return self

    def planner_metadata(self) -> dict:
        """Return the exact JSON-compatible interface consumed by Module 05."""
        return self.model_dump(mode="json", exclude={"template_file"})
