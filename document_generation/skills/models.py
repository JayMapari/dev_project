"""Validated metadata models for portable Agent Skills."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator


class SkillMetadata(BaseModel):
    """The standard SKILL.md frontmatter, without its instruction body."""

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    name: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=64)]
    description: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=1024)]
    license: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1)] | None = None
    compatibility: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=500)] | None = None
    metadata: dict[str, str] = Field(default_factory=dict)
    allowed_tools: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1)] | None = Field(
        default=None, alias="allowed-tools"
    )

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        # Agent Skills permits lowercase Unicode alphanumeric characters and single hyphens.
        parts = value.split("-")
        if (
            len(value) > 64
            or any(not part for part in parts)
            or any(not (char.isdigit() or (char.isalpha() and char.islower())) for part in parts for char in part)
        ):
            raise ValueError("name must contain lowercase letters, numbers, and single hyphens only")
        return value

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: dict[str, str]) -> dict[str, str]:
        if any(not key.strip() for key in value):
            raise ValueError("metadata keys must not be empty")
        return value


__all__ = ["SkillMetadata"]
