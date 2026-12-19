"""Authenticated client for the isolated Module 06 Linux compiler service."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Sequence

from document_generation.compilation.compiler import (
    AuthorizedAsset,
    CompilationConfig,
    CompilationIssue,
    CompilationResult,
    PDFCompiler,
)
from document_generation.templates.registry import TemplateRegistry, TemplateRegistryError
from document_generation.templates.renderer import RenderedDocument, verify_rendered_document


class ContainerPDFCompiler:
    """Send Module 04 signed renders to the private TeX Live service.

    The application validates the process-local render signature and asset
    authorization before handing the same signed source to the worker. Both
    processes must receive the same DOCUMENT_RENDER_SIGNING_KEY.
    """

    def __init__(
        self,
        service_url: str,
        token: str | None = None,
        *,
        config: CompilationConfig | None = None,
        registry: TemplateRegistry | None = None,
        request_timeout_seconds: float = 120,
    ) -> None:
        parsed = urllib.parse.urlsplit(service_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("service_url must be an operator-configured HTTP(S) service origin")
        if parsed.path not in {"", "/"}:
            raise ValueError("service_url must be an origin without a path")
        if not 1 <= request_timeout_seconds <= 300:
            raise ValueError("request_timeout_seconds must be between 1 and 300")
        self.service_url = service_url.rstrip("/")
        self.token = token if token is not None else os.environ.get("DOCUMENT_COMPILER_TOKEN", "")
        self.config = config or CompilationConfig(backend="pdflatex", distribution="texlive")
        self.registry = registry or TemplateRegistry()
        self.request_timeout_seconds = request_timeout_seconds

    def compile_document(
        self,
        rendered: RenderedDocument,
        *,
        authorized_assets: Sequence[AuthorizedAsset] = (),
    ) -> CompilationResult:
        compilation_id = str(uuid.uuid4())
        started = time.monotonic()
        template_id = getattr(rendered, "template_id", "unknown")
        template_version = getattr(rendered, "template_version", "unknown")

        def fail(category: str, message: str) -> CompilationResult:
            return CompilationResult(
                compilation_id=compilation_id, status="failed", backend="pdflatex",
                duration_ms=round((time.monotonic() - started) * 1000),
                errors=(CompilationIssue(category=category, message=message),),
                template_id=template_id, template_version=template_version,
            )

        if not self.token or len(self.token.encode("utf-8")) < 32:
            return fail("compiler_unavailable", "Container compiler authentication is not configured.")
        if not isinstance(rendered, RenderedDocument) or not verify_rendered_document(rendered):
            return fail("invalid_source", "Input must be an unmodified source result from the Module 04 renderer.")
        try:
            metadata = self.registry.get(rendered.template_id)
        except TemplateRegistryError:
            return fail("invalid_source", "Source template is not registered by the application.")
        if rendered.template_version != metadata.template_version:
            return fail("invalid_source", "Rendered source template version is not registered.")
        try:
            encoded_source = rendered.latex.encode("utf-8", errors="strict")
        except (AttributeError, UnicodeEncodeError):
            return fail("invalid_source", "Rendered LaTeX source is not valid UTF-8 text.")
        if not encoded_source or len(encoded_source) > self.config.max_source_bytes:
            return fail("resource_limit", "LaTeX source is empty or exceeds the configured size limit.")
        if PDFCompiler._unsafe_source(rendered.latex):
            return fail("invalid_source", "LaTeX source contains file or process access commands outside the Module 04 template contract.")

        try:
            with tempfile.TemporaryDirectory(
                prefix="docgen-handoff-",
                dir=str(self.config.temporary_root) if self.config.temporary_root else None,
            ) as work_name:
                work = Path(work_name).resolve()
                error = PDFCompiler(self.config, registry=self.registry)._stage_assets(
                    rendered.latex, authorized_assets, rendered.asset_manifest, work
                )
                if error:
                    return fail(error.category, error.message)
                files = []
                for asset in sorted(authorized_assets, key=lambda item: item.source_path):
                    staged = work.joinpath(*Path(asset.source_path).parts)
                    content = staged.read_bytes()
                    files.append({
                        "asset_ref": asset.asset_ref,
                        "source_path": asset.source_path,
                        "content_base64": base64.b64encode(content).decode("ascii"),
                    })
                payload = {
                    "rendered": {
                        "document_id": rendered.document_id,
                        "template_id": rendered.template_id,
                        "template_version": rendered.template_version,
                        "latex": rendered.latex,
                        "reference_ids": list(rendered.reference_ids),
                        "asset_manifest": [list(item) for item in rendered.asset_manifest],
                        "warnings": list(rendered.warnings),
                        "source_integrity": rendered.source_integrity,
                    },
                    "assets": files,
                }
                body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                max_body = self.config.max_source_bytes + self.config.max_asset_bytes * max(1, len(files)) * 2 + 1_000_000
                if len(body) > min(max_body, 64_000_000):
                    return fail("resource_limit", "Compilation request exceeds the configured handoff size limit.")
                signature = hmac.new(self.token.encode(), body, hashlib.sha256).hexdigest()
                request = urllib.request.Request(
                    f"{self.service_url}/compile",
                    data=body,
                    headers={
                        "Authorization": f"Bearer {self.token}",
                        "Content-Type": "application/json",
                        "X-Compiler-Request-Signature": signature,
                    },
                    method="POST",
                )
                with urllib.request.urlopen(request, timeout=self.request_timeout_seconds) as response:
                    response_body = response.read(min(64_000_000, self.config.max_artifact_bytes * 2 + 2_000_000))
                    response_signature = response.headers.get("X-Compiler-Response-Signature", "")
                expected_signature = hmac.new(self.token.encode(), response_body, hashlib.sha256).hexdigest()
                if not hmac.compare_digest(response_signature, expected_signature):
                    return fail("invalid_output", "Container compiler returned an unauthenticated result.")
                result_data = json.loads(response_body.decode("utf-8"))
                artifact = result_data.pop("artifact_base64", None)
                artifact_bytes = base64.b64decode(artifact, validate=True) if artifact is not None else None
                result_data["artifact_bytes"] = artifact_bytes
                result = CompilationResult.model_validate(result_data)
                if result.template_id != rendered.template_id or result.template_version != rendered.template_version:
                    return fail("invalid_output", "Container compiler result does not match the requested template.")
                if result.artifact_bytes and len(result.artifact_bytes) > self.config.max_artifact_bytes:
                    return fail("resource_limit", "Container compiler artifact exceeds the configured size limit.")
                return result
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                return fail("resource_limit", "Container compiler is at its bounded concurrency limit; retry later.")
            return fail("compiler_unavailable", f"Container compiler request failed with HTTP {exc.code}.")
        except (urllib.error.URLError, TimeoutError, OSError):
            return fail("compiler_unavailable", "Container compiler could not be reached or exceeded its request timeout.")
        except (ValueError, TypeError, json.JSONDecodeError):
            return fail("invalid_output", "Container compiler returned an invalid result.")
