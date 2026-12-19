"""Private, local document OCR and image extraction with bounded work queues."""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from config.settings import get_settings
from database import db
from uploads.storage import LocalResourceStorage

logger = logging.getLogger(__name__)
_converter_cache = threading.local()


class ResourceOcrError(Exception):
    """An extraction error safe to persist without user content or local paths."""


def _normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def _native_text_usable(text: str) -> bool:
    cleaned = _normalise(text)
    compact = [char for char in cleaned if not char.isspace()]
    if len(compact) < 8:
        return bool(compact)
    return sum(char.isalnum() for char in compact) / len(compact) >= 0.3


def _page_sources(path: Path, mime_type: str, max_pages: int) -> tuple[list[dict], dict[int, str]]:
    """Inspect PDF text-layer availability without rendering or saving page images."""
    if mime_type != "application/pdf":
        return ([{"page_no": 1, "native_text_characters": 0, "extraction_method": "docling_ocr"}], {})
    try:
        reader = PdfReader(str(path), strict=False)
        if reader.is_encrypted:
            raise ResourceOcrError("Encrypted PDF files are not supported for processing.")
        if len(reader.pages) > max_pages:
            raise ResourceOcrError(f"This service processes at most {max_pages} PDF pages per file.")
        native: dict[int, str] = {}
        pages = []
        for index, page in enumerate(reader.pages, start=1):
            try:
                text = page.extract_text() or ""
            except Exception:
                text = ""
            usable = _native_text_usable(text)
            native[index] = text if usable else ""
            pages.append({
                "page_no": index,
                "native_text_characters": len(text.strip()),
                "native_text_usable": usable,
                # OCR is enabled for image-only and uncovered regions. Exact text-item
                # attribution is added below by matching Docling text to this layer.
                "extraction_method": "native_text_and_ocr_for_uncovered_regions" if usable
                else "docling_ocr",
            })
        return pages, native
    except ResourceOcrError:
        raise
    except Exception:
        raise ResourceOcrError("The PDF could not be inspected for processing.") from None


def _safe_export(value: Any, *, text_budget: list[int]) -> Any:
    """Keep Docling's structure and provenance while stripping file/image payloads."""
    if isinstance(value, dict):
        result = {}
        for key, child in value.items():
            folded = str(key).casefold()
            if folded in {
                "uri", "image", "image_data", "image_bytes", "file_path", "source_path",
                "filename", "file_name", "origin", "source",
            }:
                continue
            result[key] = _safe_export(child, text_budget=text_budget)
        return result
    if isinstance(value, (list, tuple)):
        return [_safe_export(child, text_budget=text_budget) for child in value]
    if isinstance(value, str):
        # Bounding all textual fields prevents a pathological document from turning
        # extracted text into an unbounded database row or API response.
        if text_budget[0] <= 0:
            return ""
        if len(value) > text_budget[0]:
            clipped = value[:text_budget[0]]
            text_budget[0] = 0
            return clipped
        if len(value) > 0:
            text_budget[0] -= len(value)
        return value
    if value is None or isinstance(value, (bool, int, float)):
        return value
    # Docling's export_to_dict should contain JSON values. Avoid serializing opaque
    # runtime objects or their reprs, which can include local paths.
    return None


def _page_no(item: dict) -> int | None:
    provenance = item.get("prov") or []
    for source in provenance:
        if isinstance(source, dict) and isinstance(source.get("page_no"), int):
            return source["page_no"]
    return None


def _collect_text_fields(value: Any) -> list[str]:
    """Collect text-bearing nodes, including Docling table cells."""
    collected: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).casefold() == "text" and isinstance(child, str) and child.strip():
                collected.append(child)
            elif isinstance(child, (dict, list, tuple)):
                collected.extend(_collect_text_fields(child))
    elif isinstance(value, (list, tuple)):
        for child in value:
            collected.extend(_collect_text_fields(child))
    return collected


def _annotate_sources(document: dict, native_text: dict[int, str], image_input: bool) -> None:
    """Mark every Docling text item as native, OCR, or deliberately ambiguous."""
    for item in document.get("texts", []):
        if not isinstance(item, dict):
            continue
        page = _page_no(item)
        item_text = _normalise(str(item.get("text", "")))
        native_page = _normalise(native_text.get(page or -1, ""))
        if image_input or not native_page:
            origin = "docling_ocr"
        elif item_text and item_text in native_page:
            origin = "native_pdf_text"
        else:
            # A PDF can contain native text and scanned regions on the same page.
            # A text item not found in its page text layer came from OCR or another
            # Docling layout transform; retain this uncertainty instead of guessing.
            origin = "ocr_or_unmatched_pdf_text"
        item["extraction_source"] = origin
    for item in document.get("tables", []):
        if isinstance(item, dict):
            page = _page_no(item)
            native_page = _normalise(native_text.get(page or -1, ""))
            item["extraction_source"] = "docling_ocr" if image_input or not native_page else "native_or_ocr_table"


def _docling_converter(*, language: str, timeout: float):
    """Import Docling lazily so upload/auth/database paths remain usable without it."""
    cached = getattr(_converter_cache, "converter", None)
    if cached and cached[0] == (language, timeout):
        return cached[1], cached[2]
    try:
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import (
            AcceleratorOptions,
            PdfPipelineOptions,
            RapidOcrOptions,
        )
        from docling.document_converter import DocumentConverter, ImageFormatOption, PdfFormatOption
        from docling import __version__ as docling_version
    except ImportError:
        raise ResourceOcrError("The local Docling OCR engine is not installed.") from None

    pipeline = PdfPipelineOptions()
    # Docling's PDF-aware OCR mode uses native PDF text where it is sound and OCRs
    # image-only or uncovered regions. It also enables per-page repair below.
    pipeline.do_ocr = True
    pipeline.do_table_structure = True
    pipeline.ocr_options = RapidOcrOptions(
        lang=[language],
        detect_orientation=True,
        replace_broken_text_layer=True,
    )
    pipeline.document_timeout = timeout
    pipeline.enable_remote_services = False
    pipeline.allow_external_plugins = False
    pipeline.accelerator_options = AcceleratorOptions(num_threads=1)
    converter = DocumentConverter(
        allowed_formats=[InputFormat.PDF, InputFormat.IMAGE],
        format_options={
            InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline),
            InputFormat.IMAGE: ImageFormatOption(pipeline_options=pipeline),
        },
    )
    _converter_cache.converter = ((language, timeout), converter, docling_version)
    return converter, docling_version


def _docling_convert(path: Path, *, language: str, timeout: float):
    converter, version = _docling_converter(language=language, timeout=timeout)
    return converter.convert(path), version


def extract_resource(path: Path, mime_type: str, *, max_pages: int, timeout: float,
                     language: str, max_output_chars: int) -> tuple[dict, str, str, bool]:
    """Run Docling locally and return structured, bounded text/provenance."""
    page_sources, native_text = _page_sources(path, mime_type, max_pages)
    result, version = _docling_convert(path, language=language, timeout=timeout)
    doc = getattr(result, "document", None)
    if doc is None:
        raise ResourceOcrError("Docling did not return a document.")
    try:
        exported = doc.export_to_dict()
    except Exception:
        raise ResourceOcrError("Docling could not export the processed document.") from None
    if not isinstance(exported, dict):
        raise ResourceOcrError("Docling returned an unsupported document structure.")

    _annotate_sources(exported, native_text, mime_type != "application/pdf")
    clean = _safe_export(exported, text_budget=[max_output_chars])
    data = {
        "schema": "docling-resource-extraction-v1",
        "content_trust": "untrusted_uploaded_document",
        "source_mime_type": mime_type,
        "pages": page_sources,
        "text": "\n".join(
            _collect_text_fields(clean.get("texts", []))
            + _collect_text_fields(clean.get("tables", []))
        ),
        # Retain Docling's item hierarchy, table cells, page numbers and bounding
        # boxes. Embedded image bytes and local file URIs are deliberately omitted.
        "document": clean,
    }
    serialized = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    if len(serialized) > max_output_chars:
        raise ResourceOcrError("Extracted content exceeds the configured storage limit.")

    status = getattr(getattr(result, "status", None), "value", getattr(result, "status", ""))
    errors = getattr(result, "errors", None) or []
    partial = "partial" in str(status).casefold() or bool(errors)
    if errors:
        # Do not persist raw parser errors: they can contain filenames or text.
        data["warnings"] = ["Docling reported one or more page processing errors."]
    return data, "docling", str(version), partial


class ResourceOcrQueue:
    """A per-process bounded queue with restart recovery and graceful shutdown."""

    def __init__(self, storage_path: str, *, workers: int, pending: int,
                 max_pages: int, timeout: float, language: str, max_output_chars: int):
        self.storage = LocalResourceStorage(storage_path)
        self.workers = workers
        self.pending = pending
        self.max_pages = max_pages
        self.timeout = timeout
        self.language = language
        self.max_output_chars = max_output_chars
        self._executor: ThreadPoolExecutor | None = None
        self._slots = threading.BoundedSemaphore(workers + pending)
        self._lock = threading.Lock()

    @classmethod
    def from_settings(cls) -> "ResourceOcrQueue":
        settings = get_settings()
        return cls(
            settings.resource_storage_path,
            workers=settings.resource_ocr_concurrency,
            pending=settings.resource_ocr_queue_size,
            max_pages=settings.resource_ocr_max_pages,
            timeout=settings.resource_ocr_timeout_seconds,
            language=settings.resource_ocr_language,
            max_output_chars=settings.resource_ocr_max_output_chars,
        )

    def start(self) -> None:
        with self._lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=self.workers, thread_name_prefix="resource-ocr"
                )

    def enqueue(self, resource: dict) -> bool:
        self.start()
        if not self._slots.acquire(blocking=False):
            db.set_resource_status(
                resource["resource_id"], resource["owner_id"], "failed",
                "The local processing queue is full. Try again later.",
            )
            return False
        with self._lock:
            executor = self._executor
        if executor is None:
            self._slots.release()
            return False
        try:
            future = executor.submit(self._process, resource)
            future.add_done_callback(self._release_slot)
            return True
        except RuntimeError:
            self._slots.release()
            return False

    def resume_pending(self) -> int:
        queued = 0
        for resource in db.list_pending_resources(self.workers + self.pending + 1):
            if not self.enqueue(resource):
                # enqueue() marks saturation as failed; a retry is possible by
                # starting processing again from a future explicit retry route.
                continue
            queued += 1
        return queued

    def _release_slot(self, _future: Future) -> None:
        self._slots.release()

    def _process(self, resource: dict) -> None:
        resource_id, owner_id = resource["resource_id"], resource["owner_id"]
        if not db.set_resource_status(resource_id, owner_id, "processing", None):
            return
        current = db.get_resource_for_owner(resource_id, owner_id)
        if current is None:
            return
        started = time.perf_counter()
        try:
            path = self.storage.path_for(current["storage_location"])
            if not path.is_file():
                raise ResourceOcrError("The private source file is unavailable for processing.")
            data, engine, version, partial = extract_resource(
                path,
                current["mime_type"],
                max_pages=self.max_pages,
                timeout=self.timeout,
                language=self.language,
                max_output_chars=self.max_output_chars,
            )
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            completed_at = datetime.now(timezone.utc).isoformat()
            if not db.save_resource_extraction(
                resource_id,
                owner_id,
                data=data,
                engine=engine,
                engine_version=version,
                processing_duration_ms=elapsed_ms,
                completed_at=completed_at,
            ):
                return
            db.set_resource_status(
                resource_id, owner_id, "partially_processed" if partial else "processed",
                "Some pages could not be fully processed." if partial else None,
            )
        except ResourceOcrError as exc:
            db.set_resource_status(resource_id, owner_id, "failed", str(exc))
        except Exception as exc:
            logger.warning("Local resource extraction failed (%s)", type(exc).__name__)
            db.set_resource_status(
                resource_id, owner_id, "failed",
                "The local document processing pipeline could not process this file.",
            )

    def shutdown(self) -> None:
        with self._lock:
            executor, self._executor = self._executor, None
        if executor is not None:
            executor.shutdown(wait=True, cancel_futures=False)
