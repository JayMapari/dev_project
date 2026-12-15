"""PDF text extraction for user-provided documents."""
from pathlib import Path


def extract_pdf_text(path: str | Path) -> str:
    """Extract text from a local PDF file using pypdf."""
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception as exc:
        raise RuntimeError(f"Could not read PDF: {exc}") from exc
