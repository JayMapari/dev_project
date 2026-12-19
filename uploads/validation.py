"""Content-based validation for the first supported document and image formats."""
from __future__ import annotations

import warnings
from dataclasses import dataclass
from pathlib import Path
from threading import BoundedSemaphore

from PIL import Image, UnidentifiedImageError
from pypdf import PdfReader


class UploadValidationError(Exception):
    """A file does not match an allowed, parseable resource format."""


class UnsupportedResourceType(UploadValidationError):
    """The extension or declared MIME type is not in the allowlist."""


@dataclass(frozen=True)
class ValidatedContent:
    extension: str
    mime_type: str
    image_width: int | None = None
    image_height: int | None = None
    page_count: int | None = None


_EXTENSION_MIME = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
}
_SIGNATURE_MIME = {
    b"\x89PNG\r\n\x1a\n": "image/png",
    b"\xff\xd8\xff": "image/jpeg",
}
_PIL_FORMAT_MIME = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}
_IMAGE_DECODE_SLOT = BoundedSemaphore(1)


def safe_original_filename(filename: str | None) -> str:
    """Keep a bounded basename for display only; never use it as a storage path."""
    if not filename:
        raise UploadValidationError("A filename is required.")
    basename = filename.replace("\\", "/").split("/")[-1]
    basename = "".join(char for char in basename if ord(char) >= 32 and ord(char) != 127).strip()
    if not basename or basename in {".", ".."}:
        raise UploadValidationError("The filename is invalid.")
    if len(basename) > 255:
        raise UploadValidationError("Filenames must be 255 characters or fewer.")
    return basename


def validate_content(
    path: Path,
    filename: str,
    declared_mime: str | None,
    *,
    max_image_dimension: int,
    max_image_pixels: int,
    max_pdf_pages: int,
) -> ValidatedContent:
    """Require extension, client MIME, file signature, and parser to agree."""
    extension = Path(filename).suffix.lower().lstrip(".")
    expected_mime = _EXTENSION_MIME.get(extension)
    if expected_mime is None:
        raise UnsupportedResourceType("Supported formats are PDF, PNG, JPG, JPEG, and WebP.")
    claimed_mime = (declared_mime or "").split(";", 1)[0].strip().lower()
    if claimed_mime != expected_mime:
        raise UnsupportedResourceType("The declared MIME type does not match the file extension.")

    with path.open("rb") as stream:
        prefix = stream.read(1024)
    if extension == "pdf":
        detected = "application/pdf" if b"%PDF-" in prefix else None
    elif prefix.startswith(b"RIFF") and prefix[8:12] == b"WEBP":
        detected = "image/webp"
    else:
        detected = next((mime for signature, mime in _SIGNATURE_MIME.items()
                         if prefix.startswith(signature)), None)
    if detected != expected_mime:
        raise UnsupportedResourceType("The file signature does not match the declared file type.")

    if expected_mime == "application/pdf":
        try:
            reader = PdfReader(str(path), strict=True)
            if reader.is_encrypted:
                raise UploadValidationError("Encrypted PDFs are not supported.")
            pages = len(reader.pages)
            if not pages:
                raise UploadValidationError("The PDF contains no pages.")
            if pages > max_pdf_pages:
                raise UploadValidationError(f"PDFs are limited to {max_pdf_pages} pages.")
        except UploadValidationError:
            raise
        except Exception:
            raise UploadValidationError("The PDF is corrupted or unreadable.") from None
        return ValidatedContent(extension, expected_mime, page_count=pages)

    try:
        with _IMAGE_DECODE_SLOT, warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(path) as image:
                actual_mime = _PIL_FORMAT_MIME.get(image.format or "")
                width, height = image.size
                frames = getattr(image, "n_frames", 1)
                if actual_mime != expected_mime:
                    raise UnsupportedResourceType("The decoded image format does not match its extension.")
                if width < 1 or height < 1 or width > max_image_dimension or height > max_image_dimension:
                    raise UploadValidationError("Image dimensions exceed the configured limit.")
                if width * height > max_image_pixels:
                    raise UploadValidationError("Image pixel count exceeds the configured limit.")
                if frames > 1:
                    raise UploadValidationError("Animated images are not supported.")
                # Fully decode after dimensions are bounded, so truncated image payloads are rejected.
                image.load()
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise UploadValidationError("The image exceeds the safe decoding limit.") from None
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
        raise UploadValidationError("The image is corrupted or unreadable.") from None
    return ValidatedContent(extension, expected_mime, image_width=width, image_height=height)
