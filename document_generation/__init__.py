"""Public interfaces for validated, renderer-independent documents."""
from document_generation.adapter import ResearchOutputAdapterError, research_output_to_document
from document_generation.schema import (
    Appendix,
    AuthorMetadata,
    Citation,
    CodeBlock,
    ContentBlock,
    Document,
    DocumentContent,
    DocumentLimits,
    DocumentMetadata,
    EquationBlock,
    ExtensionBlock,
    FigureBlock,
    FormattingConfig,
    FormattingOverrides,
    HeaderFooterConfig,
    ListBlock,
    ListItem,
    PageMargins,
    PageNumbering,
    ParagraphBlock,
    Reference,
    ResearchFinding,
    Section,
    TableBlock,
)
from document_generation.planning_schema import (
    AppendixPlan,
    AppendixSubsection,
    CitationPlacement,
    ContentBlockMapping,
    DocumentPlan,
    FigurePlacement,
    OutlineSection,
    PageBudget,
    PlanningWarning,
    TablePlacement,
)
from document_generation.templates import (
    AppliedDocumentPlan, DocumentTemplateRenderer, RenderedDocument, TemplateMetadata,
    TemplateRegistry, TemplateResolver, apply_document_plan, latex_escape,
)

__all__ = [
    "Appendix", "AuthorMetadata", "Citation", "CodeBlock", "ContentBlock", "Document",
    "DocumentContent", "DocumentLimits", "DocumentMetadata", "EquationBlock", "ExtensionBlock", "FigureBlock",
    "FormattingConfig", "FormattingOverrides", "HeaderFooterConfig", "ListBlock", "ListItem",
    "PageMargins", "PageNumbering", "ParagraphBlock", "Reference", "ResearchFinding", "Section",
    "TableBlock", "ResearchOutputAdapterError", "research_output_to_document", "AppendixPlan", "AppendixSubsection",
    "CitationPlacement", "ContentBlockMapping", "DocumentPlan", "FigurePlacement", "OutlineSection",
    "PageBudget", "PlanningWarning", "TablePlacement", "AppliedDocumentPlan", "DocumentTemplateRenderer",
    "RenderedDocument", "TemplateMetadata", "TemplateRegistry", "TemplateResolver", "apply_document_plan",
    "latex_escape",
]
