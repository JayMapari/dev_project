# PDF Compilation Engine (Module 06)

Module 06 accepts only an unmodified, process-signed `RenderedDocument` from Module 04. It creates a private temporary workspace, writes the generated `.tex`, stages only manifest-matched local assets from configured roots, runs the explicitly selected compiler without a shell, validates the resulting PDF, copies the PDF bytes into `CompilationResult`, and removes the workspace.

```text
Module 04 RenderedDocument + signed asset manifest
                 │
                 ▼
PDFCompiler ── isolated temp workspace ── latexmk OR pdflatex
                 │
                 ├── bounded diagnostics and warnings
                 └── validated PDF bytes copied to result → workspace cleanup
```

The compiler is independently callable; it does not import LangGraph, FastAPI, Gemini, or the research graph.

Repository inspection found an existing `api/paper_pdf.py` ReportLab renderer used by a research-paper API route. It accepts the legacy paper dictionary and returns PDF bytes, while Module 06 accepts Module 04's signed LaTeX `RenderedDocument`; the interfaces and formatting engines differ, so the existing route remains untouched and this compiler is not a duplicate adapter for it.

## Public interfaces

```python
from pathlib import Path

from document_generation.compilation import (
    AuthorizedAsset, CompilationConfig, PDFCompiler,
    check_compiler_available, parse_compilation_logs, validate_pdf_artifact,
)

config = CompilationConfig(
    backend="latexmk",              # explicit alternative: "pdflatex"
    timeout_seconds=90,
    allowed_asset_roots=(Path("private-resource-store"),),
)
availability = check_compiler_available(config)
rendered = DocumentTemplateRenderer().render(document, template, asset_paths={"fig-1": "figures/chart.png"})
result = PDFCompiler(config).compile_document(rendered, authorized_assets=[
    AuthorizedAsset(asset_ref="fig-1", source_path="figures/chart.png",
                    local_path=Path("private-resource-store/chart.png")),
])
if result.status == "succeeded":
    Path("paper.pdf").write_bytes(result.artifact_bytes)
```

- `check_compiler_available(config)` checks only the configured backend. It never silently falls back from `latexmk` to `pdflatex`.
- `compile_document(rendered, authorized_assets=...)` returns a `CompilationResult` for success and expected failure modes.
- `parse_compilation_logs(log, max_log_bytes=...)` extracts bounded errors and warnings without exposing full local paths or document source excerpts.
- `validate_pdf_artifact(bytes, max_size_bytes=...)` checks the PDF signature, parser readability, encryption, and page count.

`CompilationResult` includes compilation ID/status, backend, in-memory artifact reference, PDF bytes, elapsed milliseconds, size, page count, warnings, structured errors, and template ID/version. `artifact_ref` is `memory:<compilation-id>`, not a durable storage URL. The caller owns the returned bytes and must persist, serve, expire, or delete them. The temporary workspace is always removed after the call. A serialized render result cannot be compiled in another process because its integrity signature is process-local; a future worker-based Module 07 needs an authenticated cross-process render envelope or a signed artifact handoff.

## Configuration and backend behavior

`CompilationConfig` validates backend/executable, timeout, source/artifact/log/asset caps, temporary root, authorized asset roots and extensions, distribution behavior, and pass count. `latexmk` is the default and uses `-norc`, bounded repeats, noninteractive/halt-on-error options, and `-no-shell-escape`. The [latexmk manual](https://tug.ctan.org/support/latexmk/latexmk.pdf) documents `-norc`; the [pdfTeX manual](https://ctan.mirror.norbert-ruehl.de/systems/doc/pdftex/manual/pdftex-a.pdf) documents `-no-shell-escape`. On Windows, a trusted `latexmk.pl` can be launched with Perl as an argument-list subprocess; no shell is used. `pdflatex` is an explicit alternative and is rerun only as needed for references, up to the configured pass limit. The total compile deadline covers all passes.

MiKTeX compiler paths or `distribution="miktex"` add MiKTeX's `--disable-installer`, so missing packages fail instead of downloading/installing during compilation. [MiKTeX documents](https://docs.miktex.org/manual/texfeatures.html) that this option disables missing-package installation. TeX Live paths omit this MiKTeX-only flag. Install packages before running the service.

## Template class and package dependencies

All templates use pdfLaTeX-compatible source:

| Template | Class | Packages used by the bundled source |
| --- | --- | --- |
| General research paper | `article` | `geometry`, `graphicx`, `booktabs`, `array`, `fontenc`, `mathptmx` (or selected bundled font package) |
| IEEE conference paper | `IEEEtran` with `conference` option | `graphicx`, `booktabs`, `array`; IEEE keywords environment is supplied by IEEEtran |
| Technical report | `report` | `geometry`, `graphicx`, `booktabs`, `array`, `fontenc`, `mathptmx` (or selected bundled font package) |
| Literature review | `article` | `geometry`, `graphicx`, `booktabs`, `array`, `fontenc`, `mathptmx` (or selected bundled font package) |

### Windows development

Install TeX Live or MiKTeX using its official installer, then ensure the selected `latexmk` or `pdflatex` executable is on `PATH` (or configure its executable path). Include `IEEEtran`, geometry, graphics, booktabs/array, and the selected font packages in the local installation. MiKTeX supports Windows installation and package management, but runtime installation is explicitly disabled by this engine. [MiKTeX installation guide](https://miktex.org/howto/install-miktex)

### Linux/Debian Docker deployment

Install dependencies during image construction (Docker configuration is outside this module), for example:

```sh
apt-get update && apt-get install -y --no-install-recommends \
  latexmk texlive-latex-base texlive-latex-recommended texlive-latex-extra \
  texlive-fonts-recommended texlive-publishers lmodern
```

Debian's `texlive-publishers` package contains `IEEEtran.cls`. [Debian package file list](https://packages.debian.org/bookworm/all/texlive-publishers/filelist). Do not install missing packages from the running compiler process.

## Errors and warnings

Structured error categories include `compiler_unavailable`, `invalid_source`, `missing_package`, `missing_asset`, `syntax_error`, `timeout`, `resource_limit`, `invalid_output`, `unresolved_reference`, and `subprocess_error`. Warnings include overfull/underfull boxes, generic package/LaTeX warnings, missing glyphs, and missing fonts. Unresolved citations/references are errors even if the compiler exits with code zero. The compiler does not rewrite source to address warnings.

## Security model and production boundary

- Source integrity is authenticated by Module 04's process-local signature. Source size, template registration, and template version are checked before starting a process.
- Compiler arguments are fixed argument arrays; `shell=False`. Configuration accepts an executable path/name for the selected backend, never command text or arguments.
- `latexmk -norc` disables user latexmk initialization files. The child environment omits user TeX search/config variables and uses the private workspace for HOME/TEMP. MiKTeX's automatic package installer is explicitly disabled.
- `-no-shell-escape` is passed to TeX. Module 04-generated source also rejects file/process access primitives such as `\\input`, `\\include`, `\\openout`, and `\\write`.
- Assets must be present in the signed Module 04 manifest, explicitly authorized for this call, under a configured asset root, of an allowed type and size, and copied to safe relative paths inside the workspace. Symlink assets and path traversal are rejected. External URLs are never fetched.
- Logs are drained continuously but retained only up to the configured byte cap. Source, asset, PDF, and total wall-clock limits are checked.
- Timeout handling terminates the process tree (`taskkill /T /F` on Windows; process-group signals on POSIX). The compiler never runs with `shell=True`.

These controls do **not** replace OS isolation. Before compiling documents from untrusted external users, run the compiler in a dedicated, non-root container or equivalent sandbox with a read-only minimal TeX installation, a private quota-limited writable directory, CPU/memory/PID limits, no application secrets, a restricted syscall profile, and denied outbound network access. Also pin and patch the TeX distribution and compiler binaries. TeX package code and a compiler binary still have filesystem/process attack surface; shell escape being disabled alone is insufficient.

## Verification and limitations

Mocked unit tests exercise command construction, timeout/failure handling, log caps, asset authorization, temporary cleanup, PDF parsing, and byte preservation. They use generated fixture PDFs only to test artifact validation and are not evidence of a LaTeX compile. Optional real-compilation tests compile representative documents through all four templates when a TeX distribution is installed.

On the implementation host, neither `latexmk` nor `pdflatex` was discoverable, so real compilation was not run; the four optional real-compiler tests are skipped. Install a distribution and rerun `tests/test_document_compilation.py` to verify real output. PDF compilation does not validate visual layout or establish IEEE/conference publication compliance.

## Module 07 integration contract

Module 07 should call Module 04 and Module 06 in the same process (or provide a separately authenticated render handoff), pass only explicit asset files from a server-authorized private asset store, treat `CompilationResult.errors` as structured user-safe failures, persist the returned PDF bytes in a private artifact store, and implement ownership checks, retention, download authorization, and deletion. Module 06 adds no API, database persistence, workflow node, or frontend behavior.
