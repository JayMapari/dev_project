"""No-LLM document-to-skill selection using Module 02 document metadata."""

from __future__ import annotations

from dataclasses import dataclass

from document_generation.schema import Document
from document_generation.skills.config import DEFAULT_SKILL_RESOLVER_CONFIG, SkillResolverConfig
from document_generation.skills.models import SkillMetadata
from document_generation.skills.registry import SkillNotFoundError, SkillRegistry


class SkillResolutionError(ValueError):
    """No safe deterministic skill mapping exists for a document."""


class UnsupportedDocumentTypeError(SkillResolutionError):
    """The document type is not registered for skill selection."""


@dataclass(frozen=True)
class SkillSelection:
    skill: SkillMetadata
    matched_by: str
    document_type: str
    template_id: str


class SkillResolver:
    """Resolve skills in explicit, template, document-type, fallback order."""

    def __init__(
        self,
        registry: SkillRegistry,
        config: SkillResolverConfig = DEFAULT_SKILL_RESOLVER_CONFIG,
    ) -> None:
        self.registry = registry
        self.config = config

    def resolve(self, document: Document, *, explicit_skill: str | None = None) -> SkillSelection:
        """Select a skill for a validated document without using an LLM."""
        document_type = document.metadata.document_type
        template_id = document.formatting.template_id

        if explicit_skill is not None:
            return self._selection(explicit_skill, "explicit", document_type, template_id)

        if template_id is not None:
            skill_name = self._lookup(self.config.template_id_to_skill, template_id)
            if skill_name is not None:
                return self._selection(skill_name, "template", document_type, template_id)

        skill_name = self._lookup(self.config.document_type_to_skill, document_type)
        if skill_name is not None:
            return self._selection(skill_name, "document_type", document_type, template_id)

        if self.config.fallback_skill is not None:
            return self._selection(self.config.fallback_skill, "fallback", document_type, template_id)

        raise UnsupportedDocumentTypeError(
            f"No document skill is registered for type {document_type!r} "
            f"or template {template_id!r}; register a mapping or select an explicit skill."
        )

    def _selection(self, name: str, matched_by: str, document_type: str, template_id: str) -> SkillSelection:
        try:
            skill = self.registry.get_skill_metadata(name)
        except SkillNotFoundError as exc:
            raise SkillResolutionError(f"Configured skill {name!r} is unavailable or ambiguous.") from exc
        return SkillSelection(skill, matched_by, document_type, template_id)

    @staticmethod
    def _lookup(mapping, key: str) -> str | None:
        normalized = key.strip().casefold()
        for configured_key, skill_name in mapping.items():
            if configured_key.strip().casefold() == normalized:
                return skill_name
        return None


__all__ = ["SkillResolutionError", "SkillResolver", "SkillSelection", "UnsupportedDocumentTypeError"]
