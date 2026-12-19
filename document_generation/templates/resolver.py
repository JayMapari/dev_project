"""Deterministic template selection; no model call or filesystem lookup per request."""
from __future__ import annotations

from document_generation.schema import Document
from document_generation.templates.registry import TemplateRegistry, TemplateRegistryError


class TemplateResolutionError(ValueError):
    pass


class TemplateResolver:
    def __init__(self, registry: TemplateRegistry) -> None:
        self.registry = registry

    def resolve(self, document: Document, *, skill_id: str | None = None, template_id: str | None = None):
        requested = template_id or (document.formatting.template_id if document.formatting.template_id != "generic" else None)
        if requested:
            try: selected = self.registry.get(requested)
            except TemplateRegistryError as exc: raise TemplateResolutionError(str(exc)) from exc
            self._check(selected, document, skill_id)
            return selected
        doc_type = document.metadata.document_type.casefold()
        matches = [m for m in self.registry.list_templates() if doc_type in {x.casefold() for x in m.compatible_document_types}]
        if skill_id:
            skill_matches = [m for m in matches if skill_id.casefold() in {x.casefold() for x in m.compatible_skill_ids}]
            if skill_matches: matches = skill_matches
        if len(matches) != 1:
            raise TemplateResolutionError("No unique template is registered for the document type and selected skill")
        self._check(matches[0], document, skill_id)
        return matches[0]

    @staticmethod
    def _check(metadata, document, skill_id):
        if document.metadata.document_type.casefold() not in {x.casefold() for x in metadata.compatible_document_types}:
            raise TemplateResolutionError(f"Template {metadata.template_id!r} does not support document type {document.metadata.document_type!r}")
        if skill_id and skill_id.casefold() not in {x.casefold() for x in metadata.compatible_skill_ids}:
            raise TemplateResolutionError(f"Template {metadata.template_id!r} is incompatible with skill {skill_id!r}")
