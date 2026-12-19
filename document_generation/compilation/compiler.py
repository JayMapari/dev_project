"""Cross-platform isolated LaTeX compiler with bounded inputs, time, and logs."""
from __future__ import annotations

import hashlib
import io
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from pypdf import PdfReader

from document_generation.templates.metadata import TemplateMetadata
from document_generation.templates.registry import TemplateRegistry, TemplateRegistryError
from document_generation.templates.renderer import RenderedDocument, verify_rendered_document


CompilerBackend = Literal["latexmk", "pdflatex"]
CompilationStatus = Literal["succeeded", "failed"]
ErrorCategory = Literal[
    "compiler_unavailable", "invalid_source", "missing_package", "missing_asset", "syntax_error",
    "timeout", "resource_limit", "invalid_output", "unresolved_reference", "subprocess_error",
]


class CompilationConfig(BaseModel):
    """Application-owned compiler settings. `executable` is one executable, never a command line."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    backend: CompilerBackend = "latexmk"
    distribution: Literal["auto", "miktex", "texlive"] = "auto"
    executable: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=1024)] | None = None
    timeout_seconds: float = Field(default=90.0, strict=True, gt=0, le=900)
    max_source_bytes: int = Field(default=2_000_000, strict=True, ge=1024, le=20_000_000)
    max_artifact_bytes: int = Field(default=30_000_000, strict=True, ge=1024, le=200_000_000)
    max_log_bytes: int = Field(default=1_000_000, strict=True, ge=1024, le=20_000_000)
    max_asset_bytes: int = Field(default=20_000_000, strict=True, ge=1, le=100_000_000)
    temporary_root: Path | None = None
    allowed_asset_roots: tuple[Path, ...] = ()
    allowed_asset_types: tuple[str, ...] = ("png", "jpg", "jpeg", "pdf")
    max_compilation_passes: int = Field(default=3, strict=True, ge=1, le=5)

    @field_validator("executable")
    @classmethod
    def executable_is_one_approved_binary(cls, value: str | None, info) -> str | None:
        if value is None:
            return None
        if any(char in value for char in "\x00\r\n;|&<>`"):
            raise ValueError("executable must name one binary; command arguments are not accepted")
        basename = PureWindowsPath(value).name.casefold() if "\\" in value else Path(value).name.casefold()
        backend = info.data.get("backend", "latexmk")
        permitted = {"latexmk", "latexmk.exe", "latexmk.pl"} if backend == "latexmk" else {"pdflatex", "pdflatex.exe"}
        if basename not in permitted:
            raise ValueError(f"executable must identify the configured {backend} binary")
        return value

    @field_validator("allowed_asset_types")
    @classmethod
    def asset_types_are_safe(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        cleaned = tuple(item.casefold().removeprefix(".") for item in value)
        if not cleaned or len(set(cleaned)) != len(cleaned) or any(not re.fullmatch(r"[a-z0-9]{2,8}", item) for item in cleaned):
            raise ValueError("allowed_asset_types must be unique simple extensions without dots")
        return cleaned

    @field_validator("allowed_asset_roots")
    @classmethod
    def asset_roots_are_unique(cls, value: tuple[Path, ...]) -> tuple[Path, ...]:
        normalized = tuple(path.expanduser().resolve() for path in value)
        if len(set(normalized)) != len(normalized):
            raise ValueError("allowed_asset_roots must be unique")
        return normalized


class AuthorizedAsset(BaseModel):
    """A caller-authorized local file and the exact relative path rendered into TeX."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    asset_ref: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=80)]
    source_path: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=240)]
    local_path: Path

    @field_validator("source_path")
    @classmethod
    def source_path_is_relative_and_safe(cls, value: str) -> str:
        if "\\" in value or "\x00" in value or re.match(r"^[A-Za-z]:", value):
            raise ValueError("asset source_path must be a safe relative POSIX path")
        path = PurePosixPath(value)
        if path.is_absolute() or any(part in {"", ".", ".."} for part in value.split("/")) or not re.fullmatch(r"[A-Za-z0-9._/-]+", value):
            raise ValueError("asset source_path must be a safe relative POSIX path")
        return value


class CompilationIssue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    category: ErrorCategory
    message: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=300)]
    diagnostic: Annotated[str, StringConstraints(strict=True, max_length=1000)] = ""


class CompilationWarning(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    code: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=80)]
    message: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=500)]


class CompilationResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, arbitrary_types_allowed=True)

    compilation_id: str
    status: CompilationStatus
    backend: CompilerBackend
    artifact_ref: str | None = None
    artifact_bytes: bytes | None = None
    duration_ms: int = Field(ge=0)
    output_file_size_bytes: int | None = Field(default=None, ge=0)
    page_count: int | None = Field(default=None, ge=0)
    warnings: tuple[CompilationWarning, ...] = ()
    errors: tuple[CompilationIssue, ...] = ()
    template_id: str
    template_version: str
    log_truncated: bool = False


class CompilerAvailability(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    available: bool
    backend: CompilerBackend
    compiler_name: str
    message: str


class PDFArtifactValidation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    valid: bool
    file_size_bytes: int
    page_count: int | None = None
    error: str | None = None


class ParsedCompilationLog(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    warnings: tuple[CompilationWarning, ...] = ()
    errors: tuple[CompilationIssue, ...] = ()
    truncated: bool = False


_DIAGNOSTIC_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"LaTeX Error: File ['`\"](?P<file>[^'`\"]+\.(?:sty|cls))['`\"] not found", re.I), "missing_package"),
    (re.compile(r"(?:File|file) ['`\"](?P<file>[^'`\"]+)['`\"] not found", re.I), "missing_asset"),
    (re.compile(r"Citation [`'].*?[`'].*?undefined|There were undefined citations", re.I), "unresolved_reference"),
    (re.compile(r"Reference [`'].*?[`'].*?undefined|There were undefined references", re.I), "unresolved_reference"),
    (re.compile(r"! (?:LaTeX Error:|Undefined control sequence|Emergency stop|Missing \\begin\{document\})", re.I), "syntax_error"),
)


def _safe_diagnostic(line: str) -> str:
    line = re.sub(r"(?i)\b[A-Z]:\\[^\s]+", "<local-path>", line)
    line = re.sub(r"(?<!\w)/(?:[^\s:]+/)*[^\s:]+", "<local-path>", line)
    # TeX can echo source lines containing document text; keep only concise diagnostic headers.
    if re.match(r"^l\.\d+", line.strip()):
        return ""
    return line.strip()[:1000]


def parse_compilation_logs(log: str | bytes, *, max_log_bytes: int = 1_000_000) -> ParsedCompilationLog:
    """Extract concise diagnostics from a byte-bounded compiler log."""
    raw = log.encode("utf-8", errors="replace") if isinstance(log, str) else bytes(log)
    truncated = len(raw) > max_log_bytes
    text = raw[:max_log_bytes].decode("utf-8", errors="replace")
    warnings: list[CompilationWarning] = []
    errors: list[CompilationIssue] = []
    seen: set[tuple[str, str]] = set()
    for raw_line in text.splitlines():
        line = _safe_diagnostic(raw_line)
        if not line:
            continue
        category = next((kind for pattern, kind in _DIAGNOSTIC_PATTERNS if pattern.search(raw_line)), None)
        if category:
            if category == "unresolved_reference":
                key = (category, line)
                if key not in seen:
                    errors.append(CompilationIssue(category=category, message="LaTeX contains unresolved citations or references.", diagnostic=line))
                    seen.add(key)
            else:
                message = {
                    "missing_package": "A required LaTeX package or document class is unavailable.",
                    "missing_asset": "A referenced local asset could not be found.",
                    "syntax_error": "LaTeX reported a source syntax error.",
                }[category]
                key = (category, line)
                if key not in seen:
                    errors.append(CompilationIssue(category=category, message=message, diagnostic=line))
                    seen.add(key)
            continue
        warning_code = None
        if re.search(r"Overfull \\hbox|Overfull \\vbox", raw_line, re.I): warning_code = "overfull_box"
        elif re.search(r"Underfull \\hbox|Underfull \\vbox", raw_line, re.I): warning_code = "underfull_box"
        elif re.search(r"Missing character: There is no", raw_line, re.I): warning_code = "missing_glyph"
        elif re.search(r"Font .* not found|font .* unavailable|Font shape .* undefined", raw_line, re.I): warning_code = "missing_font"
        elif re.search(r"Package .* Warning:|LaTeX Warning:", raw_line, re.I): warning_code = "latex_warning"
        if warning_code:
            key = (warning_code, line)
            if key not in seen and len(warnings) < 200:
                warnings.append(CompilationWarning(code=warning_code, message=line[:500]))
                seen.add(key)
    return ParsedCompilationLog(warnings=tuple(warnings), errors=tuple(errors[:200]), truncated=truncated)


def validate_pdf_artifact(pdf: bytes, *, max_size_bytes: int = 30_000_000) -> PDFArtifactValidation:
    """Check PDF signature, bounded size, parser readability, encryption, and page count."""
    size = len(pdf)
    if size <= 0 or size > max_size_bytes:
        return PDFArtifactValidation(valid=False, file_size_bytes=size, error="PDF artifact is empty or exceeds the configured size limit.")
    if not pdf.startswith(b"%PDF-"):
        return PDFArtifactValidation(valid=False, file_size_bytes=size, error="Output does not have a PDF signature.")
    try:
        reader = PdfReader(io.BytesIO(pdf), strict=True)
        if reader.is_encrypted:
            return PDFArtifactValidation(valid=False, file_size_bytes=size, error="Encrypted PDF artifacts are not accepted.")
        pages = len(reader.pages)
        if pages < 1:
            return PDFArtifactValidation(valid=False, file_size_bytes=size, error="PDF has no readable pages.")
        return PDFArtifactValidation(valid=True, file_size_bytes=size, page_count=pages)
    except Exception:
        return PDFArtifactValidation(valid=False, file_size_bytes=size, error="Compiler output is not a readable PDF artifact.")


def _compiler_path(config: CompilationConfig) -> Path | None:
    names = ("latexmk.exe", "latexmk") if config.backend == "latexmk" else ("pdflatex.exe", "pdflatex")
    if config.executable:
        candidate = Path(config.executable).expanduser()
        if candidate.is_file() and _native_executable(candidate):
            return candidate.resolve()
        found = shutil.which(config.executable)
        if found and _native_executable(Path(found)):
            return Path(found).resolve()
        return None
    for name in names:
        found = shutil.which(name)
        if found and _native_executable(Path(found)):
            return Path(found).resolve()
    if config.backend == "latexmk":
        # TeX Live for Windows may expose latexmk as a Perl script rather than a native launcher.
        for directory in os.environ.get("PATH", "").split(os.pathsep):
            if not directory.strip():
                continue
            script = Path(directory) / "latexmk.pl"
            if script.is_file():
                return script.resolve()
    return None


def _native_executable(path: Path) -> bool:
    return os.name != "nt" or path.suffix.casefold() not in {".bat", ".cmd"}


def check_compiler_available(config: CompilationConfig | None = None) -> CompilerAvailability:
    config = config or CompilationConfig()
    path = _compiler_path(config)
    name = "latexmk" if config.backend == "latexmk" else "pdflatex"
    if path is not None and path.suffix.casefold() == ".pl" and shutil.which("perl") is None:
        path = None
        message = "latexmk requires Perl on PATH; install the TeX distribution's Perl runtime."
    else:
        message = f"{name} is available." if path else f"{name} was not found; install a TeX distribution or configure this backend explicitly."
    return CompilerAvailability(
        available=path is not None,
        backend=config.backend,
        compiler_name=name,
        message=message,
    )


class PDFCompiler:
    """Compile a signed Module 04 render result and return PDF bytes before cleanup."""

    def __init__(self, config: CompilationConfig | None = None, *, registry: TemplateRegistry | None = None) -> None:
        self.config = config or CompilationConfig()
        self.registry = registry or TemplateRegistry()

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

        def result(status, *, artifact=None, validation=None, warnings=(), errors=(), truncated=False):
            elapsed = round((time.monotonic() - started) * 1000)
            return CompilationResult(
                compilation_id=compilation_id, status=status, backend=self.config.backend,
                artifact_ref=f"memory:{compilation_id}" if artifact is not None else None,
                artifact_bytes=artifact, duration_ms=elapsed,
                output_file_size_bytes=validation.file_size_bytes if validation else None,
                page_count=validation.page_count if validation else None,
                warnings=tuple(warnings), errors=tuple(errors), template_id=template_id,
                template_version=template_version, log_truncated=truncated,
            )

        if not isinstance(rendered, RenderedDocument) or not verify_rendered_document(rendered):
            return result("failed", errors=(CompilationIssue(category="invalid_source", message="Input must be an unmodified source result from the Module 04 renderer."),))
        try:
            metadata = self.registry.get(rendered.template_id)
        except TemplateRegistryError:
            return result("failed", errors=(CompilationIssue(category="invalid_source", message="Source template is not registered by the application."),))
        if rendered.template_version != metadata.template_version:
            return result("failed", errors=(CompilationIssue(category="invalid_source", message="Rendered source template version is not registered."),))
        try:
            source = rendered.latex.encode("utf-8", errors="strict")
        except (AttributeError, UnicodeEncodeError):
            return result("failed", errors=(CompilationIssue(category="invalid_source", message="Rendered LaTeX source is not valid UTF-8 text."),))
        if not source or len(source) > self.config.max_source_bytes:
            return result("failed", errors=(CompilationIssue(category="resource_limit", message="LaTeX source is empty or exceeds the configured size limit."),))
        if self._unsafe_source(source.decode("utf-8")):
            return result("failed", errors=(CompilationIssue(category="invalid_source", message="LaTeX source contains file or process access commands outside the Module 04 template contract."),))
        availability = check_compiler_available(self.config)
        if not availability.available:
            return result("failed", errors=(CompilationIssue(category="compiler_unavailable", message=availability.message),))

        try:
            with tempfile.TemporaryDirectory(prefix="docgen-", dir=str(self.config.temporary_root) if self.config.temporary_root else None) as work_name:
                work = Path(work_name).resolve()
                try: os.chmod(work, 0o700)
                except OSError: pass  # Windows ACLs are inherited from the configured temp root.
                source_file = work / "document.tex"
                source_file.write_bytes(source)
                asset_error = self._stage_assets(rendered.latex, authorized_assets, rendered.asset_manifest, work)
                if asset_error:
                    return result("failed", errors=(asset_error,))
                log_buffer = bytearray()
                log_truncated = False
                timed_out = False
                last_return_code = 0
                passes = self.config.max_compilation_passes if self.config.backend == "pdflatex" else 1
                deadline = time.monotonic() + self.config.timeout_seconds
                for pass_number in range(passes):
                    command = self._command(availability, work, source_file)
                    try:
                        remaining_seconds = max(0.001, deadline - time.monotonic())
                        return_code, captured, was_truncated, timed_out = self._run(command, work, remaining_seconds)
                    except OSError:
                        return result("failed", errors=(CompilationIssue(category="subprocess_error", message="The configured compiler process could not be started."),))
                    last_return_code = return_code
                    room = max(0, self.config.max_log_bytes - len(log_buffer))
                    log_buffer.extend(captured[:room])
                    log_truncated = log_truncated or was_truncated or len(captured) > room
                    if timed_out:
                        break
                    if return_code != 0:
                        break
                    if self.config.backend == "pdflatex" and pass_number + 1 < passes:
                        output = bytes(log_buffer).decode("utf-8", errors="replace")
                        if not re.search(r"undefined (?:references|citations)|Rerun to get cross-references", output, re.I):
                            break
                parsed = parse_compilation_logs(bytes(log_buffer), max_log_bytes=self.config.max_log_bytes)
                parsed_errors = list(parsed.errors)
                if timed_out:
                    parsed_errors.append(CompilationIssue(category="timeout", message="LaTeX compilation exceeded the configured timeout."))
                elif last_return_code != 0 and not parsed_errors:
                    parsed_errors.append(CompilationIssue(category="syntax_error", message="LaTeX compiler exited unsuccessfully.", diagnostic=f"exit code {last_return_code}"))
                if parsed_errors:
                    return result("failed", warnings=parsed.warnings, errors=tuple(parsed_errors), truncated=log_truncated or parsed.truncated)
                pdf_path = work / "document.pdf"
                if not pdf_path.is_file():
                    return result("failed", warnings=parsed.warnings, errors=(CompilationIssue(category="invalid_output", message="Compiler did not produce the expected PDF artifact."),), truncated=log_truncated)
                size = pdf_path.stat().st_size
                if size > self.config.max_artifact_bytes:
                    return result("failed", warnings=parsed.warnings, errors=(CompilationIssue(category="resource_limit", message="Generated PDF exceeds the configured size limit."),), truncated=log_truncated)
                pdf = pdf_path.read_bytes()
                validation = validate_pdf_artifact(pdf, max_size_bytes=self.config.max_artifact_bytes)
                if not validation.valid:
                    return result("failed", warnings=parsed.warnings, errors=(CompilationIssue(category="invalid_output", message=validation.error or "Compiler output is not a valid PDF."),), truncated=log_truncated)
                return result("succeeded", artifact=pdf, validation=validation,
                              warnings=parsed.warnings, truncated=log_truncated or parsed.truncated)
        except (OSError, ValueError):
            return result("failed", errors=(CompilationIssue(category="subprocess_error", message="Compilation workspace could not be created or accessed."),))

    @staticmethod
    def _unsafe_source(source: str) -> bool:
        forbidden = re.compile(r"\\(?:input|include|openin|openout|read|write|special|catcode)\b", re.I)
        return bool(forbidden.search(source) or "\\write18" in source.casefold())

    def _command(self, availability: CompilerAvailability, work: Path, source: Path) -> list[str]:
        executable = _compiler_path(self.config)
        if executable is None:
            raise FileNotFoundError
        prefix = [str(executable)]
        if executable.suffix.casefold() == ".pl":
            perl = shutil.which("perl")
            if perl is None: raise FileNotFoundError
            prefix = [perl, str(executable)]
        if self.config.backend == "latexmk":
            options = ["-latexoption=-no-shell-escape"]
            if self._is_miktex(executable): options.append("-latexoption=--disable-installer")
            return [*prefix, "-norc", "-pdf", "-interaction=nonstopmode", "-halt-on-error",
                    "-file-line-error", *options, f"-max_repeat={self.config.max_compilation_passes}",
                    f"-outdir={work}", source.name]
        miktex_args = ["--disable-installer"] if self._is_miktex(executable) else []
        return [*prefix, *miktex_args, "-interaction=nonstopmode", "-halt-on-error", "-file-line-error",
                "-no-shell-escape", f"-output-directory={work}", source.name]

    def _is_miktex(self, executable: Path) -> bool:
        if self.config.distribution != "auto":
            return self.config.distribution == "miktex"
        return "miktex" in str(executable).casefold()

    def _run(self, command: list[str], work: Path, timeout_seconds: float) -> tuple[int, bytes, bool, bool]:
        executable_dirs = [Path(command[0])]
        if len(command) > 1 and command[1].casefold().endswith("latexmk.pl"):
            executable_dirs.append(Path(command[1]))
        env = _compiler_environment(work, executable_dirs)
        kwargs = {"args": command, "cwd": str(work), "stdin": subprocess.DEVNULL,
                  "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT, "shell": False, "env": env}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kwargs["start_new_session"] = True
        process = subprocess.Popen(**kwargs)
        collected = bytearray()
        truncated = False

        def drain():
            nonlocal truncated
            stream = process.stdout
            if stream is None: return
            while True:
                chunk = stream.read(8192)
                if not chunk: break
                room = max(0, self.config.max_log_bytes - len(collected))
                if room:
                    collected.extend(chunk[:room])
                if len(chunk) > room:
                    truncated = True

        reader = threading.Thread(target=drain, name="latex-log-reader", daemon=True)
        reader.start()
        timed_out = False
        try:
            return_code = process.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
            self._terminate_tree(process)
            try: return_code = process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill(); return_code = process.wait()
        reader.join(timeout=5)
        if reader.is_alive() and process.stdout:
            process.stdout.close()
            reader.join(timeout=1)
        return return_code, bytes(collected), truncated, timed_out

    @staticmethod
    def _terminate_tree(process: subprocess.Popen) -> None:
        if os.name == "nt":
            try:
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, check=False, timeout=5, shell=False)
            except (OSError, subprocess.TimeoutExpired):
                process.kill()
        else:
            try: os.killpg(process.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError): return
            try: process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try: os.killpg(process.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError): pass

    def _stage_assets(self, source: str, assets: Sequence[AuthorizedAsset], manifest: Sequence[tuple[str, str]], work: Path) -> CompilationIssue | None:
        referenced = re.findall(r"\\includegraphics(?:\[[^\]]*\])?\{([^{}]+)\}", source)
        asset_map: dict[str, AuthorizedAsset] = {}
        authorized_map: dict[str, str] = {}
        for asset in assets:
            if asset.source_path in asset_map:
                return CompilationIssue(category="invalid_source", message="Authorized asset paths must be unique.")
            asset_map[asset.source_path] = asset
            if asset.asset_ref in authorized_map:
                return CompilationIssue(category="invalid_source", message="Authorized asset identifiers must be unique.")
            authorized_map[asset.asset_ref] = asset.source_path
        manifest_map = dict(manifest)
        if set(manifest_map) - set(authorized_map):
            return CompilationIssue(category="missing_asset", message="A figure asset from the signed Module 04 manifest was not authorized for compilation.")
        if authorized_map != manifest_map:
            return CompilationIssue(category="invalid_source", message="Authorized assets do not match the signed Module 04 asset manifest.")
        if set(referenced) != set(asset_map):
            missing = set(referenced) - set(asset_map)
            extra = set(asset_map) - set(referenced)
            if missing:
                return CompilationIssue(category="missing_asset", message="A referenced figure asset was not explicitly authorized.")
            if extra:
                return CompilationIssue(category="invalid_source", message="Only assets referenced by this rendered source may be staged.")
        roots = tuple(root.resolve() for root in self.config.allowed_asset_roots if root.is_dir())
        for relative, asset in asset_map.items():
            if PurePosixPath(relative).suffix.lower().lstrip(".") not in self.config.allowed_asset_types:
                return CompilationIssue(category="invalid_source", message="Asset extension is not allowed by compiler configuration.")
            if asset.local_path.expanduser().is_symlink():
                return CompilationIssue(category="invalid_source", message="Symbolic-link assets are not accepted.")
            try:
                local = asset.local_path.expanduser().resolve(strict=True)
            except OSError:
                return CompilationIssue(category="missing_asset", message="An authorized local asset is unavailable.")
            if not local.is_file() or local.is_symlink() or not any(_is_relative_to(local, root) for root in roots):
                return CompilationIssue(category="invalid_source", message="Asset path is outside configured authorized asset roots.")
            if local.suffix.casefold().lstrip(".") not in self.config.allowed_asset_types:
                return CompilationIssue(category="invalid_source", message="Local asset file extension is not allowed.")
            if local.suffix.casefold() != PurePosixPath(relative).suffix.casefold():
                return CompilationIssue(category="invalid_source", message="Authorized asset extension must match the rendered source path.")
            try:
                content = _read_bounded_file(local, self.config.max_asset_bytes)
            except OverflowError:
                return CompilationIssue(category="resource_limit", message="An authorized asset exceeds the configured size limit.")
            except OSError:
                return CompilationIssue(category="missing_asset", message="An authorized local asset could not be read.")
            destination = work.joinpath(*PurePosixPath(relative).parts)
            if not _is_relative_to(destination.resolve(), work):
                return CompilationIssue(category="invalid_source", message="Asset destination escapes the temporary workspace.")
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(content)
        return None


def _compiler_environment(work: Path, executables: Sequence[Path]) -> dict[str, str]:
    env: dict[str, str] = {}
    system_path = os.defpath
    executable_dirs = [str(path.parent.resolve()) for path in executables]
    env["PATH"] = os.pathsep.join([*executable_dirs, system_path])
    for key in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "LANG", "LC_ALL"):
        value = os.environ.get(key)
        if value is not None: env[key] = value
    if os.name == "nt" and env.get("SYSTEMROOT"):
        env["PATH"] += os.pathsep + str(Path(env["SYSTEMROOT"]) / "System32")
    env.update({"HOME": str(work), "USERPROFILE": str(work), "TEMP": str(work), "TMP": str(work)})
    return env


def _is_relative_to(path: Path, root: Path) -> bool:
    try: path.relative_to(root); return True
    except ValueError: return False


def _read_bounded_file(path: Path, limit: int) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit: raise OverflowError
    return data


def compile_document(
    rendered: RenderedDocument,
    *,
    config: CompilationConfig | None = None,
    authorized_assets: Sequence[AuthorizedAsset] = (),
) -> CompilationResult:
    return PDFCompiler(config).compile_document(rendered, authorized_assets=authorized_assets)
