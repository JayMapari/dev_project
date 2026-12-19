"""Local OCR unit tests plus opt-in Docling end-to-end fixtures."""
from __future__ import annotations

import io
import os
import threading
import time
import tracemalloc
import uuid
from importlib.util import find_spec

import pytest
import psutil
from fastapi import HTTPException
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from sqlalchemy import text

from config.settings import get_settings
from database import db
from uploads import ocr
from uploads.api import resource_extraction
from uploads.storage import LocalResourceStorage
from uploads.validation import UploadValidationError, validate_content


def _peak_rss_bytes() -> int:
    """Read the process high-water working set on Windows or Linux."""
    if os.name == "nt":
        info = psutil.Process().memory_info()
        return int(getattr(info, "peak_wset", info.rss))
    try:
        import resource

        high_water = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return int(high_water if os.name == "darwin" else high_water * 1024)
    except (ImportError, OSError, ValueError):
        pass
    return 0


def _native_pdf(text_value: str) -> bytes:
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font_dictionary = DictionaryObject()
    font_dictionary.update({NameObject("/Type"): NameObject("/Font"),
                            NameObject("/Subtype"): NameObject("/Type1"),
                            NameObject("/BaseFont"): NameObject("/Helvetica")})
    font = writer._add_object(font_dictionary)
    font_resources = DictionaryObject()
    font_resources[NameObject("/F1")] = font
    resources = DictionaryObject()
    resources[NameObject("/Font")] = font_resources
    page[NameObject("/Resources")] = resources
    safe = text_value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = DecodedStreamObject()
    content = writer._add_object(stream)
    content.set_data(f"BT /F1 24 Tf 72 700 Td ({safe}) Tj ET".encode("ascii"))
    page[NameObject("/Contents")] = content
    target = io.BytesIO()
    writer.write(target)
    return target.getvalue()


def _image(text_lines: list[str], *, size=(1600, 600), font_size=48, rotate=0) -> bytes:
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=font_size)
    for index, line in enumerate(text_lines):
        draw.text((48, 32 + index * (font_size + 28)), line, fill="black", font=font)
    if rotate:
        image = image.rotate(rotate, expand=True, fillcolor="white")
    target = io.BytesIO()
    image.save(target, format="PNG")
    return target.getvalue()


def _image_pdf(image_bytes: bytes) -> bytes:
    image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    target = io.BytesIO()
    image.save(target, format="PDF", resolution=144)
    return target.getvalue()


def test_page_origin_detection_marks_native_and_scanned_pages(tmp_path):
    native_path = tmp_path / "native.pdf"
    native_path.write_bytes(_native_pdf("Native layer phrase"))
    pages, native = ocr._page_sources(native_path, "application/pdf", 10)
    assert pages[0]["extraction_method"] == "native_text_and_ocr_for_uncovered_regions"
    assert "Native layer phrase" in native[1]

    scanned_path = tmp_path / "scan.pdf"
    scanned_path.write_bytes(_image_pdf(_image(["Scanned words appear here"])))
    pages, native = ocr._page_sources(scanned_path, "application/pdf", 10)
    assert pages[0]["extraction_method"] == "docling_ocr"
    assert native[1].strip() == ""


def test_item_provenance_labels_distinguish_native_and_ocr_text():
    export = {"texts": [
        {"text": "Native words", "prov": [{"page_no": 1, "bbox": {"l": 0}}]},
        {"text": "recognized from scan", "prov": [{"page_no": 2, "bbox": {"l": 0}}]},
    ], "tables": []}
    ocr._annotate_sources(export, {1: "Native words in the PDF layer"}, False)
    assert export["texts"][0]["extraction_source"] == "native_pdf_text"
    assert export["texts"][1]["extraction_source"] == "docling_ocr"


def test_export_scrubs_image_payloads_and_caps_text():
    exported = {"texts": [{"text": "abcdefgh", "uri": "file:///private/source.png"}],
                "pictures": [{"image": "sensitive image bytes", "self_ref": "#/pictures/0"}]}
    scrubbed = ocr._safe_export(exported, text_budget=[4])
    assert scrubbed["texts"][0]["text"] == "abcd"
    assert "uri" not in scrubbed["texts"][0]
    assert "image" not in scrubbed["pictures"][0]


def test_page_limit_fails_before_docling_conversion(tmp_path):
    source = tmp_path / "too-many.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=10, height=10)
    writer.add_blank_page(width=10, height=10)
    target = io.BytesIO()
    writer.write(target)
    source.write_bytes(target.getvalue())
    with pytest.raises(ocr.ResourceOcrError, match="at most 1 PDF pages"):
        ocr._page_sources(source, "application/pdf", 1)


@pytest.fixture
def ocr_database(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_BACKEND", "sqlite")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'ocr.db').as_posix()}")
    monkeypatch.setenv("RESOURCE_STORAGE_PATH", str(tmp_path / "objects"))
    get_settings.cache_clear()
    db.reset_engines()
    db.init_db()
    owner = "ocr-owner-" + uuid.uuid4().hex
    db.create_user(owner, "OCR owner", owner + "@example.test", "unused-hash")
    yield tmp_path, owner
    with db.connection() as connection:
        connection.execute(text("DELETE FROM resources WHERE owner_id=:owner"), {"owner": owner})
        connection.execute(text("DELETE FROM users WHERE user_id=:owner"), {"owner": owner})
    db.reset_engines()
    get_settings.cache_clear()


def _insert_resource(tmp_path, owner: str, marker: str = "fixture") -> dict:
    storage = LocalResourceStorage(tmp_path / "objects")
    staged = storage.stage(io.BytesIO(_image([marker])), 1024 * 1024)
    resource_id = str(uuid.uuid4())
    key = storage.promote(staged, resource_id, "png")
    row = {
        "resource_id": resource_id,
        "owner_id": owner,
        "research_id": None,
        "original_filename": "fixture.png",
        "mime_type": "image/png",
        "file_size": staged.size,
        "storage_location": key,
        "content_hash": staged.sha256,
        "uploaded_at": "2026-12-18T00:00:00+00:00",
        "processing_status": "uploaded",
        "processing_error": None,
    }
    db.create_resources([row])
    return row


def test_bounded_worker_persists_private_extraction_and_status(ocr_database, monkeypatch):
    tmp_path, owner = ocr_database
    resource = _insert_resource(tmp_path, owner)
    monkeypatch.setattr(ocr, "extract_resource", lambda *args, **kwargs: (
        {"text": "known fixture text", "document": {"texts": []}}, "docling", "test", False,
    ))
    queue = ocr.ResourceOcrQueue(
        str(tmp_path / "objects"), workers=1, pending=1, max_pages=2,
        timeout=2, language="en", max_output_chars=10000,
    )
    assert queue.enqueue(resource)
    queue.shutdown()
    saved = db.get_resource_for_owner(resource["resource_id"], owner)
    assert saved["processing_status"] == "processed"
    extraction = db.get_resource_extraction(resource["resource_id"], owner)
    assert extraction["data"]["text"] == "known fixture text"
    assert db.get_resource_extraction(resource["resource_id"], "another-owner") is None


def test_processing_failure_uses_safe_error_and_does_not_store_result(ocr_database, monkeypatch):
    tmp_path, owner = ocr_database
    resource = _insert_resource(tmp_path, owner)

    def fail(*_args, **_kwargs):
        raise ocr.ResourceOcrError("The local document processing pipeline could not process this file.")

    monkeypatch.setattr(ocr, "extract_resource", fail)
    queue = ocr.ResourceOcrQueue(
        str(tmp_path / "objects"), workers=1, pending=1, max_pages=2,
        timeout=2, language="en", max_output_chars=10000,
    )
    assert queue.enqueue(resource)
    queue.shutdown()
    saved = db.get_resource_for_owner(resource["resource_id"], owner)
    assert saved["processing_status"] == "failed"
    assert "fixture.png" not in saved["processing_error"]
    assert db.get_resource_extraction(resource["resource_id"], owner) is None


def test_worker_records_partial_conversion_and_retry_is_atomic(ocr_database, monkeypatch):
    tmp_path, owner = ocr_database
    resource = _insert_resource(tmp_path, owner)
    monkeypatch.setattr(ocr, "extract_resource", lambda *args, **kwargs: (
        {"text": "one page extracted", "warnings": ["page warning"]}, "docling", "test", True,
    ))
    queue = ocr.ResourceOcrQueue(
        str(tmp_path / "objects"), workers=1, pending=1, max_pages=2,
        timeout=2, language="en", max_output_chars=10000,
    )
    assert queue.enqueue(resource)
    queue.shutdown()
    saved = db.get_resource_for_owner(resource["resource_id"], owner)
    assert saved["processing_status"] == "partially_processed"
    assert "Some pages" in saved["processing_error"]
    db.set_resource_status(resource["resource_id"], owner, "failed", "safe failure")
    retried = db.claim_resource_retry(resource["resource_id"], owner)
    assert retried["processing_status"] == "uploaded"
    assert db.claim_resource_retry(resource["resource_id"], owner) is None


def test_queue_capacity_is_bounded_and_reports_saturation(ocr_database, monkeypatch):
    tmp_path, owner = ocr_database
    first = _insert_resource(tmp_path, owner, "first fixture")
    second = _insert_resource(tmp_path, owner, "second fixture")
    started, continue_work = threading.Event(), threading.Event()

    def slow(*_args, **_kwargs):
        started.set()
        assert continue_work.wait(timeout=5)
        return {"text": "done"}, "docling", "test", False

    monkeypatch.setattr(ocr, "extract_resource", slow)
    queue = ocr.ResourceOcrQueue(
        str(tmp_path / "objects"), workers=1, pending=0, max_pages=2,
        timeout=2, language="en", max_output_chars=10000,
    )
    assert queue.enqueue(first)
    assert started.wait(timeout=2)
    assert not queue.enqueue(second)
    assert db.get_resource_for_owner(second["resource_id"], owner)["processing_status"] == "failed"
    continue_work.set()
    queue.shutdown()


def test_deleting_resource_cascades_extraction_record(ocr_database):
    tmp_path, owner = ocr_database
    resource = _insert_resource(tmp_path, owner)
    assert db.save_resource_extraction(
        resource["resource_id"], owner, data={"text": "private"}, engine="docling",
        engine_version="test", processing_duration_ms=1,
        completed_at="2026-12-18T00:00:00+00:00",
    )
    assert db.delete_resource(resource["resource_id"], owner) == resource["storage_location"]
    assert db.get_resource_extraction(resource["resource_id"], owner) is None


def test_extraction_endpoint_enforces_owner_and_returns_structured_result(ocr_database):
    tmp_path, owner = ocr_database
    resource = _insert_resource(tmp_path, owner)
    db.save_resource_extraction(
        resource["resource_id"], owner, data={"text": "private phrase", "pages": []},
        engine="docling", engine_version="test", processing_duration_ms=5,
        completed_at="2026-12-18T00:00:00+00:00",
    )
    db.set_resource_status(resource["resource_id"], owner, "processed")
    result = resource_extraction(resource["resource_id"], {"user_id": owner})
    assert result["data"]["text"] == "private phrase"
    with pytest.raises(HTTPException) as denied:
        resource_extraction(resource["resource_id"], {"user_id": "other-account"})
    assert denied.value.status_code == 404


@pytest.mark.skipif(
    find_spec("docling") is None or os.getenv("RUN_DOCLING_OCR_INTEGRATION") != "1",
    reason="install pinned Docling and set RUN_DOCLING_OCR_INTEGRATION=1 for model-backed OCR fixtures",
)
def test_docling_regression_fixtures_and_performance(tmp_path):
    """Known-text digital/scanned/mixed/table/orientation fixtures and measurements."""
    native = tmp_path / "native.pdf"
    native.write_bytes(_native_pdf("Native layer phrase 4821"))
    screenshot = tmp_path / "screenshot.png"
    screenshot.write_bytes(_image(["Workshop policy", "Budget limit 4821 dollars"]))
    screenshot_image = Image.open(io.BytesIO(screenshot.read_bytes())).convert("RGB")
    jpeg = tmp_path / "screenshot.jpeg"
    screenshot_image.save(jpeg, format="JPEG", quality=95)
    webp = tmp_path / "screenshot.webp"
    screenshot_image.save(webp, format="WEBP", quality=95)
    scanned = tmp_path / "scan.pdf"
    scanned.write_bytes(_image_pdf(_image(["Scanned contract", "Amount 4821 dollars"])))
    rotated = tmp_path / "rotated.png"
    rotated.write_bytes(_image(["ROTATION CHECK ONE", "ROTATION CHECK TWO", "ROTATION CHECK THREE"], rotate=90))
    low_res = tmp_path / "low-resolution.png"
    low_res.write_bytes(_image(["Hard to read 4821"], size=(360, 100), font_size=16))

    mixed_writer = PdfWriter()
    mixed_writer.append(PdfReader(io.BytesIO(native.read_bytes())))
    mixed_writer.append(PdfReader(io.BytesIO(scanned.read_bytes())))
    mixed = tmp_path / "mixed.pdf"
    mixed_writer.write(str(mixed))

    # A simple rasterized table tests both cell OCR and table structure retention.
    table_img = Image.new("RGB", (1200, 500), "white")
    draw = ImageDraw.Draw(table_img)
    font = ImageFont.load_default(size=42)
    for x in (30, 400, 800, 1170):
        draw.line((x, 30, x, 450), fill="black", width=3)
    for y in (30, 150, 270, 390, 450):
        draw.line((30, y, 1170, y), fill="black", width=3)
    for r, row in enumerate((("Quarter", "Units", "Revenue"), ("Q1", "12", "480"), ("Q2", "19", "760"))):
        for c, value in enumerate(row):
            draw.text((50 + c * 380, 70 + r * 120), value, fill="black", font=font)
    table_path = tmp_path / "table.png"
    table_img.save(table_path, format="PNG")

    fixtures = [
        (native, "application/pdf", ["native layer phrase", "4821"]),
        (scanned, "application/pdf", ["scanned contract", "4821"]),
        (screenshot, "image/png", ["workshop policy", "4821"]),
        (jpeg, "image/jpeg", ["workshop policy", "4821"]),
        (webp, "image/webp", ["workshop policy", "4821"]),
        (table_path, "image/png", ["Quarter", "Q1", "Revenue"]),
        (rotated, "image/png", ["ROTATION CHECK"]),
        (low_res, "image/png", []),
        (mixed, "application/pdf", ["native layer phrase", "scanned contract"]),
    ]
    measurements = []
    for path, mime, expected in fixtures:
        tracemalloc.start()
        started = time.perf_counter()
        data, _engine, _version, _partial = ocr.extract_resource(
            path, mime, max_pages=10, timeout=120, language="en", max_output_chars=1_000_000,
        )
        elapsed = time.perf_counter() - started
        _current, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        peak_rss = _peak_rss_bytes()
        recognized = data["text"].casefold()
        for phrase in expected:
            assert phrase.casefold() in recognized
        measurements.append((path.name, round(elapsed, 2), peak, peak_rss))
        if path == mixed:
            assert data["pages"][0]["extraction_method"].startswith("native_text")
            assert data["pages"][1]["extraction_method"] == "docling_ocr"
        if path == native:
            assert any(item.get("extraction_source") == "native_pdf_text"
                       for item in data["document"].get("texts", []))
        if path == scanned:
            assert any(item.get("extraction_source") == "docling_ocr"
                       for item in data["document"].get("texts", []))
        if path == table_path:
            assert data["document"].get("tables")

    corrupt = tmp_path / "corrupt.png"
    corrupt.write_bytes(b"not an image")
    with pytest.raises(UploadValidationError):
        validate_content(corrupt, corrupt.name, "image/png", max_image_dimension=1000,
                         max_image_pixels=1_000_000, max_pdf_pages=10)
    print("Docling fixture (name, seconds, peak traced Python bytes, process peak RSS bytes):", measurements)
