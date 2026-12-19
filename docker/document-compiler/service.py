"""Private HTTP handoff for the existing Module 06 PDFCompiler."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Annotated, Mapping

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from document_generation.compilation import (
    AuthorizedAsset,
    CompilationConfig,
    PDFCompiler,
    check_compiler_available,
)
from document_generation.templates.renderer import RenderedDocument, verify_rendered_document

PORT = int(os.environ.get("DOCUMENT_COMPILER_PORT", "8080"))
TIMEOUT_SECONDS = int(os.environ.get("DOCUMENT_COMPILER_TIMEOUT_SECONDS", "90"))
MAX_REQUEST_BYTES = 64_000_000
MAX_RESPONSE_BYTES = 64_000_000
WORK_ROOT = Path("/tmp/work")
TOKEN = os.environ.get("DOCUMENT_COMPILER_TOKEN", "")
LOGGER = logging.getLogger("document_compiler")
COMPILE_LOCK = threading.BoundedSemaphore(1)


class RenderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    document_id: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=80)]
    template_id: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=80)]
    template_version: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=40)]
    latex: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=2_000_000)]
    reference_ids: tuple[str, ...] = ()
    asset_manifest: tuple[tuple[str, str], ...] = ()
    warnings: tuple[str, ...] = ()
    source_integrity: Annotated[str, StringConstraints(strict=True, min_length=64, max_length=64)]


class AssetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    asset_ref: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=80)]
    source_path: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=240)]
    content_base64: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=28_000_000)]


class CompileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rendered: RenderRequest
    assets: tuple[AssetRequest, ...] = Field(default=(), max_length=64)


def _token_ok() -> bool:
    return len(TOKEN.encode("utf-8")) >= 32


def _authorized(headers: Mapping[str, str], body: bytes) -> bool:
    if not _token_ok() or not hmac.compare_digest(headers.get("Authorization", ""), f"Bearer {TOKEN}"):
        return False
    expected = hmac.new(TOKEN.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(headers.get("X-Compiler-Request-Signature", ""), expected)


def _result_payload(result) -> bytes:
    data = result.model_dump(mode="json", exclude={"artifact_bytes"})
    artifact = result.artifact_bytes
    data["artifact_base64"] = base64.b64encode(artifact).decode("ascii") if artifact is not None else None
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")


def _compile(request: CompileRequest):
    rendered = RenderedDocument(**request.rendered.model_dump())
    if not verify_rendered_document(rendered):
        raise ValueError("unverified-render")
    if len(rendered.latex.encode("utf-8")) > 2_000_000:
        raise ValueError("source-size")
    with tempfile.TemporaryDirectory(prefix="job-", dir=WORK_ROOT) as temp_name:
        root = Path(temp_name).resolve()
        os.chmod(root, 0o700)
        authorized: list[AuthorizedAsset] = []
        for item in request.assets:
            asset = AuthorizedAsset(asset_ref=item.asset_ref, source_path=item.source_path, local_path=root / item.source_path)
            destination = (root / item.source_path).resolve()
            if root not in destination.parents:
                raise ValueError("unsafe-asset-path")
            content = base64.b64decode(item.content_base64, validate=True)
            if not content or len(content) > 20_000_000:
                raise ValueError("asset-size")
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(content)
            authorized.append(asset)
        config = CompilationConfig(
            backend="pdflatex",
            distribution="texlive",
            timeout_seconds=max(1, min(TIMEOUT_SECONDS, 180)),
            max_source_bytes=2_000_000,
            max_artifact_bytes=30_000_000,
            max_log_bytes=1_000_000,
            max_asset_bytes=20_000_000,
            temporary_root=WORK_ROOT,
            allowed_asset_roots=(root,),
            max_compilation_passes=3,
        )
        result = PDFCompiler(config).compile_document(rendered, authorized_assets=authorized)
        return result


class Handler(BaseHTTPRequestHandler):
    server_version = "document-compiler"
    sys_version = ""

    def log_message(self, fmt, *args):
        # Never log headers, request bodies, source text, or bearer credentials.
        return

    def _reply(self, status: int, body: bytes, *, signed: bool = False) -> None:
        if len(body) > MAX_RESPONSE_BYTES:
            status, body, signed = 500, b'{"detail":"result_too_large"}', False
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if signed and _token_ok():
            signature = hmac.new(TOKEN.encode(), body, hashlib.sha256).hexdigest()
            self.send_header("X-Compiler-Response-Signature", signature)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path != "/health":
            self._reply(404, b'{"detail":"not_found"}')
            return
        config = CompilationConfig(backend="pdflatex", distribution="texlive")
        availability = check_compiler_available(config)
        ok = _token_ok() and availability.available
        body = json.dumps({
            "status": "ready" if ok else "not_ready",
            "compiler": "pdflatex",
            "available": availability.available,
        }, separators=(",", ":")).encode()
        self._reply(200 if ok else 503, body)

    def do_POST(self):
        if self.path != "/compile":
            self._reply(404, b'{"detail":"not_found"}')
            return
        if not _token_ok():
            self._reply(503, b'{"detail":"compiler_not_configured"}')
            return
        if self.headers.get("Content-Type", "").split(";", 1)[0].strip().casefold() != "application/json":
            self._reply(415, b'{"detail":"unsupported_media_type"}')
            return
        if not hmac.compare_digest(self.headers.get("Authorization", ""), f"Bearer {TOKEN}"):
            self._reply(401, b'{"detail":"unauthorized"}')
            return
        if not COMPILE_LOCK.acquire(blocking=False):
            self._reply(429, b'{"detail":"compiler_busy"}')
            return
        try:
            self._compile_locked()
        finally:
            COMPILE_LOCK.release()

    def _compile_locked(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_REQUEST_BYTES:
            self._reply(413, b'{"detail":"request_too_large"}')
            return
        body = self.rfile.read(length)
        if not _authorized(self.headers, body):
            self._reply(401, b'{"detail":"invalid_request_signature"}')
            return
        try:
            request = CompileRequest.model_validate_json(body)
            result = _compile(request)
            response = _result_payload(result)
            self._reply(200, response, signed=True)
            LOGGER.info("compile_finished id=%s status=%s", result.compilation_id, result.status)
        except ValidationError:
            self._reply(400, b'{"detail":"invalid_compilation_request"}')
        except (ValueError, OSError):
            self._reply(400, b'{"detail":"invalid_compilation_input"}')
        except Exception:
            LOGGER.exception("compile_failed")
            self._reply(500, b'{"detail":"compilation_failed"}')

    def log_request(self, code="-", size="-"):
        # Keep access logs minimal and free of request metadata.
        LOGGER.info("request status=%s", code)


def main() -> None:
    for path in (WORK_ROOT, Path("/tmp/home"), Path("/tmp/texmf"), Path("/tmp/texmf-config"), Path("/tmp/texmf-var")):
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path, 0o700)
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    server.daemon_threads = True
    server.request_queue_size = 8
    LOGGER.info("compiler_service_started port=%s", PORT)
    server.serve_forever()


if __name__ == "__main__":
    main()
