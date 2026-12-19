"""Authenticated upload, ownership, and private storage regressions."""
from __future__ import annotations

import io
import os
import uuid

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfWriter
from sqlalchemy import text

from api.main import create_app
from config.settings import get_settings
from database import db
from uploads.storage import LocalResourceStorage


def pdf_bytes() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    target = io.BytesIO()
    writer.write(target)
    return target.getvalue()


def png_bytes(width=12, height=8) -> bytes:
    target = io.BytesIO()
    Image.new("RGB", (width, height), color=(20, 80, 180)).save(target, format="PNG")
    return target.getvalue()


@pytest.fixture
def signed_client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_BACKEND", "sqlite")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'resources.db').as_posix()}")
    monkeypatch.setenv("RESOURCE_STORAGE_PATH", str(tmp_path / "private-resources"))
    monkeypatch.setenv("RESOURCE_MAX_FILE_SIZE_MB", "1")
    monkeypatch.setenv("RESOURCE_MAX_ATTACHMENTS", "3")
    monkeypatch.setenv("RESOURCE_MAX_IMAGE_DIMENSION", "100")
    monkeypatch.setenv("RESOURCE_MAX_IMAGE_PIXELS", "10000")
    monkeypatch.setenv("RESOURCE_MAX_PDF_PAGES", "10")
    monkeypatch.setenv("RESOURCE_UPLOADS_PER_MINUTE", "20")
    monkeypatch.setenv("RESOURCE_OCR_ENABLED", "false")
    get_settings.cache_clear()
    db.reset_engines()
    with TestClient(create_app()) as client:
        response = client.post("/auth/register", json={
            "full_name": "Resource Owner", "email": f"owner-{uuid.uuid4().hex}@example.test",
            "password": "safe-pass123",
        })
        assert response.status_code == 200
        yield client, response.json()["user_id"], tmp_path / "private-resources"
    db.reset_engines()
    get_settings.cache_clear()


def upload(client, filename, data, mime, *, research_id=None):
    return client.post(
        "/resources",
        files=[("files", (filename, data, mime))],
        data={"research_id": research_id} if research_id else {},
    )


def test_valid_pdf_and_image_multiple_uploads_and_content_retrieval(signed_client):
    client, owner_id, root = signed_client
    response = client.post("/resources", files=[
        ("files", ("../../brief.pdf", pdf_bytes(), "application/pdf")),
        ("files", ("chart.png", png_bytes(), "image/png")),
        ("files", ("screen.webp", _webp_bytes(), "image/webp")),
    ])
    assert response.status_code == 201
    rows = response.json()["resources"]
    assert response.json()["count"] == 3
    assert {row["mime_type"] for row in rows} == {"application/pdf", "image/png", "image/webp"}
    assert all(row["processing_status"] == "uploaded" for row in rows)
    assert rows[0]["original_filename"] == "brief.pdf"
    for row in rows:
        stored = db.get_resource_for_owner(row["resource_id"], owner_id)
        assert stored["storage_location"].startswith("objects/")
        assert (root / stored["storage_location"]).is_file()
    content = client.get(f"/resources/{rows[0]['resource_id']}/content")
    assert content.status_code == 200
    assert content.content == pdf_bytes()
    assert content.headers["content-disposition"].startswith("attachment;")
    assert content.headers["x-content-type-options"] == "nosniff"


def _webp_bytes() -> bytes:
    target = io.BytesIO()
    Image.new("RGB", (5, 4), color=(255, 0, 0)).save(target, format="WEBP")
    return target.getvalue()


@pytest.mark.parametrize(("filename", "content", "mime", "status"), [
    ("notes.txt", b"not supported", "text/plain", 415),
    ("fake.pdf", png_bytes(), "application/pdf", 415),
    ("actual.pdf", pdf_bytes(), "image/png", 415),
    ("broken.pdf", b"%PDF-not a valid PDF", "application/pdf", 422),
    ("broken.png", b"\x89PNG\r\n\x1a\nshort", "image/png", 422),
])
def test_rejects_unsupported_mime_mismatch_and_corrupt_content(signed_client, filename, content, mime, status):
    client, _owner_id, root = signed_client
    response = upload(client, filename, content, mime)
    assert response.status_code == status
    assert client.get("/resources").json()["count"] == 0
    assert not list((root / ".tmp").glob("upload-*.part"))
    assert not list((root / "objects").glob("*"))


def test_rejects_oversized_attachment_and_too_many_files(signed_client):
    client, _owner_id, _root = signed_client
    too_large = b"%PDF-" + b"x" * (1024 * 1024)
    assert upload(client, "large.pdf", too_large, "application/pdf").status_code == 413
    response = client.post("/resources", files=[
        ("files", (f"{i}.pdf", pdf_bytes(), "application/pdf")) for i in range(4)
    ])
    assert response.status_code == 413
    assert client.get("/resources").json()["count"] == 0


def test_rejects_oversized_multipart_request_before_file_spooling(signed_client):
    client, _owner_id, _root = signed_client
    response = client.post(
        "/resources",
        content=b"x" * (4 * 1024 * 1024),
        headers={"Content-Type": "multipart/form-data; boundary=upload-limit"},
    )
    assert response.status_code == 413


def test_rejects_image_dimension_over_limit(signed_client):
    client, _owner_id, _root = signed_client
    assert upload(client, "large.png", png_bytes(101, 10), "image/png").status_code == 422


def test_duplicate_upload_conflicts_without_replacing_original(signed_client):
    client, _owner_id, _root = signed_client
    content = pdf_bytes()
    first = upload(client, "one.pdf", content, "application/pdf")
    assert first.status_code == 201
    duplicate = upload(client, "two.pdf", content, "application/pdf")
    assert duplicate.status_code == 409
    assert client.get("/resources").json()["count"] == 1


def test_owner_scoping_association_and_cross_user_isolation(signed_client, tmp_path):
    client, owner_id, _root = signed_client
    db.create_session("owned-research", "Owned query", "brief", owner_id)
    created = upload(client, "evidence.pdf", pdf_bytes(), "application/pdf", research_id="owned-research")
    assert created.status_code == 201
    resource_id = created.json()["resources"][0]["resource_id"]
    assert db.save_resource_extraction(
        resource_id, owner_id, data={"text": "private extracted phrase", "document": {}},
        engine="docling", engine_version="test", processing_duration_ms=3,
        completed_at="2026-12-18T00:00:00+00:00",
    )
    assert db.set_resource_status(resource_id, owner_id, "processed")
    assert client.get(f"/resources/{resource_id}/extraction").json()["data"]["text"] == "private extracted phrase"
    assert client.get("/resources", params={"research_id": "owned-research"}).json()["count"] == 1
    assert client.get("/resources", params={"research_id": "foreign"}).status_code == 404

    other_db = tmp_path / "resources.db"
    with TestClient(create_app()) as other:
        signed = other.post("/auth/register", json={
            "full_name": "Other Owner", "email": f"other-{uuid.uuid4().hex}@example.test",
            "password": "other-pass123",
        })
        assert signed.status_code == 200
        assert other.get(f"/resources/{resource_id}").status_code == 404
        assert other.get(f"/resources/{resource_id}/status").status_code == 404
        assert other.get(f"/resources/{resource_id}/extraction").status_code == 404
        assert other.get(f"/resources/{resource_id}/content").status_code == 404
        assert other.delete(f"/resources/{resource_id}").status_code == 404
        assert other.put(f"/resources/{resource_id}/research", json={"research_id": "owned-research"}).status_code == 404

    unattached = upload(client, "unattached.png", png_bytes(), "image/png").json()["resources"][0]
    attached = client.put(f"/resources/{unattached['resource_id']}/research", json={"research_id": "owned-research"})
    assert attached.status_code == 200 and attached.json()["research_id"] == "owned-research"
    assert client.delete(f"/resources/{unattached['resource_id']}/research").status_code == 204


def test_unauthenticated_access_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_BACKEND", "sqlite")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'unauth.db').as_posix()}")
    monkeypatch.setenv("RESOURCE_STORAGE_PATH", str(tmp_path / "private"))
    get_settings.cache_clear()
    with TestClient(create_app()) as client:
        assert client.get("/resources").status_code == 401
        assert client.post("/resources", files=[("files", ("a.pdf", pdf_bytes(), "application/pdf"))]).status_code == 401
    get_settings.cache_clear()


def test_delete_removes_private_file_and_metadata(signed_client):
    client, owner_id, root = signed_client
    record = upload(client, "remove.pdf", pdf_bytes(), "application/pdf").json()["resources"][0]
    stored = db.get_resource_for_owner(record["resource_id"], owner_id)
    storage = LocalResourceStorage(root)
    assert storage.path_for(stored["storage_location"]).exists()
    assert client.delete(f"/resources/{record['resource_id']}").status_code == 204
    assert db.get_resource_for_owner(record["resource_id"], owner_id) is None
    assert not (root / stored["storage_location"]).exists()


def test_local_storage_objects_survive_storage_instance_restart(tmp_path):
    storage = LocalResourceStorage(tmp_path / "persistent")
    staged = storage.stage(io.BytesIO(b"a test blob"), 100)
    key = storage.promote(staged, str(uuid.uuid4()), "pdf")
    restarted = LocalResourceStorage(tmp_path / "persistent")
    with restarted.open(key) as stream:
        assert stream.read() == b"a test blob"


def test_incomplete_upload_cleanup_removes_only_stale_files(tmp_path):
    storage = LocalResourceStorage(tmp_path / "cleanup")
    active = storage.temp_dir / "upload-active.part"
    stale = storage.temp_dir / "upload-stale.part"
    active.write_bytes(b"active")
    stale.write_bytes(b"stale")
    old_time = 1
    os.utime(stale, (old_time, old_time))
    assert storage.cleanup_incomplete() == 1
    assert active.exists()
    assert not stale.exists()


@pytest.mark.skipif(os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="run against PostgreSQL from the API container")
def test_postgres_resource_schema_ownership_and_duplicate_scope(monkeypatch):
    monkeypatch.setenv("DATABASE_BACKEND", "postgresql")
    get_settings.cache_clear()
    db.reset_engines()
    db.init_db()
    owner = "resource-pg-" + uuid.uuid4().hex
    research_id = "resource-pg-" + uuid.uuid4().hex
    resource_id = str(uuid.uuid4())
    digest = uuid.uuid4().hex * 2
    try:
        db.create_user(owner, "Probe", owner + "@example.invalid", "not-a-real-hash")
        db.create_session(research_id, "Resource DB probe", "brief", owner)
        db.create_resources([{
            "resource_id": resource_id, "owner_id": owner, "research_id": research_id,
            "original_filename": "probe.pdf", "mime_type": "application/pdf", "file_size": 12,
            "storage_location": "objects/" + resource_id + ".pdf", "content_hash": digest,
            "uploaded_at": "2026-01-01T00:00:00+00:00", "processing_status": "uploaded",
            "processing_error": None,
        }])
        assert db.get_resource_for_owner(resource_id, owner)["research_id"] == research_id
        assert db.get_resource_by_hash(owner, digest)["resource_id"] == resource_id
        assert db.get_resource_for_owner(resource_id, "another-user") is None
        assert db.associate_resource(resource_id, owner, None)
        assert db.get_resource_for_owner(resource_id, owner)["research_id"] is None
        assert db.delete_resource(resource_id, owner) == "objects/" + resource_id + ".pdf"
    finally:
        with db.connection() as connection:
            connection.execute(text("DELETE FROM resources WHERE resource_id=:rid"), {"rid": resource_id})
            connection.execute(text("DELETE FROM research_events WHERE research_id=:rid"), {"rid": research_id})
            connection.execute(text("DELETE FROM research_sessions WHERE research_id=:rid"), {"rid": research_id})
            connection.execute(text("DELETE FROM users WHERE user_id=:owner"), {"owner": owner})
        db.reset_engines()
        get_settings.cache_clear()
