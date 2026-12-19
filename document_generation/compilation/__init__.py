"""Independent secure PDF compilation service (Module 06)."""

from document_generation.compilation.compiler import (
    AuthorizedAsset,
    CompilerAvailability,
    CompilationConfig,
    CompilationIssue,
    CompilationResult,
    CompilationStatus,
    PDFArtifactValidation,
    PDFCompiler,
    CompilationWarning,
    ParsedCompilationLog,
    check_compiler_available,
    compile_document,
    parse_compilation_logs,
    validate_pdf_artifact,
)
from document_generation.compilation.remote import ContainerPDFCompiler
from document_generation.compilation.pdf_quality import (
    PDFFontInfo,
    PDFInspection,
    PDFPageInfo,
    PDFQualityValidator,
    PDFTextSpan,
    PDFValidationConfig,
    PDFValidationError,
    RenderedPDFPage,
    ValidationIssue,
    ValidationReport,
)

__all__ = [
    "AuthorizedAsset", "CompilerAvailability", "CompilationConfig", "CompilationIssue", "CompilationWarning",
    "CompilationResult", "CompilationStatus", "PDFArtifactValidation", "PDFCompiler",
    "ParsedCompilationLog", "ContainerPDFCompiler", "PDFFontInfo", "PDFInspection", "PDFPageInfo",
    "PDFQualityValidator", "PDFTextSpan", "PDFValidationConfig", "PDFValidationError",
    "RenderedPDFPage", "ValidationIssue", "ValidationReport", "check_compiler_available",
    "compile_document", "parse_compilation_logs", "validate_pdf_artifact",
]
