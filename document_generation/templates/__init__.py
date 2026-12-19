"""Trusted template registry and deterministic LaTeX source renderer."""

from document_generation.templates.metadata import TemplateMetadata, TemplateFormatting
from document_generation.templates.registry import TemplateRegistry, TemplateDiscoveryIssue
from document_generation.templates.resolver import TemplateResolver
from document_generation.templates.renderer import (
    AppliedDocumentPlan, DocumentTemplateRenderer, RenderedDocument,
    TemplateRenderError, TemplateCompatibilityError, UnsupportedContentBlockError,
    apply_document_plan, latex_escape,
)

__all__ = [
    "AppliedDocumentPlan", "DocumentTemplateRenderer", "RenderedDocument", "TemplateCompatibilityError",
    "TemplateDiscoveryIssue", "TemplateFormatting", "TemplateMetadata", "TemplateRegistry",
    "TemplateRenderError", "TemplateResolver", "UnsupportedContentBlockError", "apply_document_plan",
    "latex_escape",
]
