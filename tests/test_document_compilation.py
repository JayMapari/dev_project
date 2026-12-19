"""Mocked Module 06 unit tests; the optional real-compiler tests are separately marked/skipped."""
from __future__ import annotations

import io
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from pypdf import PdfWriter

from document_generation import Document, DocumentTemplateRenderer, TemplateRegistry
from document_generation.compilation import (
    AuthorizedAsset, CompilationConfig, PDFCompiler, check_compiler_available,
    parse_compilation_logs, validate_pdf_artifact,
)
from document_generation.compilation import compiler as compiler_module
from document_generation.templates.resolver import TemplateResolver


def pdf_bytes() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def document_for(document_type="research_paper", *, figure=False):
    blocks = ([{"type":"figure", "figure_id":"fig-1", "caption":"An image", "asset_ref":"asset-1"}]
              if figure else [{"type":"paragraph", "text":"Supported paper text."}])
    return Document.model_validate({"metadata":{"document_id":"compile-doc","title":"Compile test", "document_type":document_type},
        "content":{"abstract":[{"type":"paragraph","text":"Summary."}],
                   "sections":[{"section_id":"sec-1","title":"Introduction","content_blocks":blocks}]}})


def rendered_source(document=None, asset_paths=None):
    registry = TemplateRegistry()
    document = document or document_for()
    template = TemplateResolver(registry).resolve(document)
    return DocumentTemplateRenderer(registry).render(document, template, asset_paths=asset_paths)


class FakeProcess:
    def __init__(self, log=b"", code=0, *, timeout=False):
        self.stdout = io.BytesIO(log)
        self.returncode = code
        self.pid = 456
        self._timeout = timeout
        self._waits = 0

    def wait(self, timeout=None):
        self._waits += 1
        if self._timeout and self._waits == 1:
            raise subprocess.TimeoutExpired("latexmk", timeout)
        return self.returncode

    def kill(self):
        self.returncode = -9


def install_fake_compiler(monkeypatch, tmp_path, *, log=b"", code=0, timeout=False, make_pdf=True, expected_asset=None):
    monkeypatch.setattr(compiler_module, "_compiler_path", lambda config: Path("latexmk"))
    workspaces = []
    process = FakeProcess(log, code, timeout=timeout)

    def fake_popen(**kwargs):
        assert kwargs["shell"] is False
        assert "-norc" in kwargs["args"] and "-latexoption=-no-shell-escape" in kwargs["args"]
        work = Path(kwargs["cwd"])
        workspaces.append(work)
        if expected_asset is not None:
            staged = work / "figures" / "plot.png"
            assert staged.read_bytes() == expected_asset
        if make_pdf:
            (work / "document.pdf").write_bytes(pdf_bytes())
        return process

    monkeypatch.setattr(compiler_module.subprocess, "Popen", fake_popen)
    return workspaces, process


def test_configuration_pins_backend_and_rejects_command_arguments():
    with pytest.raises(ValueError):
        CompilationConfig(executable="latexmk -pdf")
    with pytest.raises(ValueError):
        CompilationConfig(backend="pdflatex", executable="pdflatex; echo bad")
    assert CompilationConfig(backend="pdflatex").backend == "pdflatex"


def test_miktex_commands_disable_automatic_package_installation(monkeypatch, tmp_path):
    executable = tmp_path / "MiKTeX" / "pdflatex.exe"
    monkeypatch.setattr(compiler_module, "_compiler_path", lambda config: executable)
    compiler = PDFCompiler(CompilationConfig(backend="pdflatex"))
    command = compiler._command(compiler_module.CompilerAvailability(available=True, backend="pdflatex", compiler_name="pdflatex", message="ok"),
                               tmp_path, tmp_path / "document.tex")
    assert "--disable-installer" in command and "-no-shell-escape" in command


def test_all_four_template_sources_render_to_signed_compiler_inputs():
    templates = [
        ("general-research-paper", "research_paper"),
        ("ieee-conference", "ieee_research_paper"),
        ("technical-report", "technical_report"),
        ("literature-review", "literature_review"),
    ]
    for template_id, document_type in templates:
        result = rendered_source(document_for(document_type))
        assert result.template_id == template_id and result.template_version == "1.0"
        assert "\\begin{document}" in result.latex and "\\end{document}" in result.latex
        assert compiler_module.verify_rendered_document(result)


def test_compiler_discovery_reports_missing_without_switching_backend(monkeypatch):
    monkeypatch.setattr(compiler_module, "_compiler_path", lambda config: None)
    result = check_compiler_available(CompilationConfig(backend="latexmk"))
    assert not result.available and result.backend == "latexmk"
    assert "latexmk" in result.message


def test_compile_returns_structured_dependency_error(monkeypatch):
    monkeypatch.setattr(compiler_module, "_compiler_path", lambda config: None)
    result = PDFCompiler().compile_document(rendered_source())
    assert result.status == "failed" and result.errors[0].category == "compiler_unavailable"


def test_success_keeps_pdf_bytes_after_workspace_cleanup_and_returns_page_count(monkeypatch, tmp_path):
    workspaces, _ = install_fake_compiler(monkeypatch, tmp_path, log=b"Overfull \\hbox (2.0pt too wide) in paragraph at lines 3--4.\n")
    result = PDFCompiler(CompilationConfig(temporary_root=tmp_path)).compile_document(rendered_source())
    assert result.status == "succeeded" and result.backend == "latexmk"
    assert result.artifact_bytes and result.artifact_bytes.startswith(b"%PDF-")
    assert result.artifact_ref == f"memory:{result.compilation_id}"
    assert result.page_count == 1 and result.output_file_size_bytes == len(result.artifact_bytes)
    assert result.warnings[0].code == "overfull_box"
    assert workspaces and not workspaces[0].exists()
    assert validate_pdf_artifact(result.artifact_bytes).valid


def test_compiler_drain_keeps_logs_bounded(monkeypatch, tmp_path):
    install_fake_compiler(monkeypatch, tmp_path, log=b"warning line\n" * 500)
    result = PDFCompiler(CompilationConfig(max_log_bytes=1024, temporary_root=tmp_path)).compile_document(rendered_source())
    assert result.status == "succeeded" and result.log_truncated


def test_signed_module04_source_is_required_and_tampering_is_rejected(monkeypatch):
    workspaces, _ = install_fake_compiler(monkeypatch, Path("."))
    signed = rendered_source()
    tampered = replace(signed, latex=signed.latex + "\\input{secrets.tex}")
    result = PDFCompiler().compile_document(tampered)
    assert result.status == "failed" and result.errors[0].category == "invalid_source"
    assert workspaces == []


def test_compile_errors_extract_missing_package_without_leaking_paths(monkeypatch, tmp_path):
    workspaces, _ = install_fake_compiler(monkeypatch, tmp_path,
        log=b"! LaTeX Error: File 'mystery.sty' not found.\n", code=1, make_pdf=False)
    result = PDFCompiler(CompilationConfig(temporary_root=tmp_path)).compile_document(rendered_source())
    assert result.status == "failed" and result.errors[0].category == "missing_package"
    assert result.artifact_bytes is None and not workspaces[0].exists()


def test_timeout_terminates_process_tree_and_cleans_workspace(monkeypatch, tmp_path):
    workspaces, _ = install_fake_compiler(monkeypatch, tmp_path, timeout=True, make_pdf=False)
    terminated = []
    monkeypatch.setattr(PDFCompiler, "_terminate_tree", staticmethod(lambda process: terminated.append(process.pid)))
    config = CompilationConfig(timeout_seconds=0.01, temporary_root=tmp_path)
    result = PDFCompiler(config).compile_document(rendered_source())
    assert result.status == "failed" and result.errors[0].category == "timeout"
    assert terminated == [456] and not workspaces[0].exists()


def test_authorized_assets_are_copied_only_from_configured_roots(monkeypatch, tmp_path):
    root = tmp_path / "private-assets"; root.mkdir()
    asset = root / "plot.png"; asset.write_bytes(b"application-owned image bytes")
    rendered = rendered_source(document_for(figure=True), {"asset-1":"figures/plot.png"})
    workspaces, _ = install_fake_compiler(monkeypatch, tmp_path, expected_asset=asset.read_bytes())
    result = PDFCompiler(CompilationConfig(allowed_asset_roots=(root,), temporary_root=tmp_path)).compile_document(
        rendered, authorized_assets=[AuthorizedAsset(asset_ref="asset-1", source_path="figures/plot.png", local_path=asset)],
    )
    assert result.status == "succeeded" and not workspaces[0].exists()


def test_unsafe_or_unmatched_assets_are_rejected(monkeypatch, tmp_path):
    with pytest.raises(ValueError):
        AuthorizedAsset(asset_ref="x", source_path="../outside.png", local_path=tmp_path / "outside.png")
    rendered = rendered_source(document_for(figure=True), {"asset-1":"figures/plot.png"})
    monkeypatch.setattr(compiler_module, "_compiler_path", lambda config: Path("latexmk"))
    result = PDFCompiler(CompilationConfig()).compile_document(rendered)
    assert result.status == "failed" and result.errors[0].category == "missing_asset"


def test_invalid_pdf_artifacts_and_bounded_log_parsing():
    invalid = validate_pdf_artifact(b"%PDF-not really", max_size_bytes=1000)
    assert not invalid.valid
    parsed = parse_compilation_logs("x" * 1000 + "\nLaTeX Warning: Citation `x' undefined.", max_log_bytes=100)
    assert parsed.truncated
    # The undefined citation lies beyond the bounded log tail and is not falsely reported.
    assert not parsed.errors
    warnings = parse_compilation_logs("LaTeX Warning: Reference `sec:x' undefined.\nMissing character: There is no x in font nullfont!")
    assert {item.code for item in warnings.warnings} == {"missing_glyph"}
    assert warnings.errors[0].category == "unresolved_reference"


def test_log_parser_extracts_layout_font_and_package_warnings():
    parsed = parse_compilation_logs(
        "Overfull \\hbox (1pt too wide)\nUnderfull \\vbox (badness 10000)\n"
        "Missing character: There is no X in font nullfont!\n"
        "LaTeX Font Warning: Font shape `T1/example/m/n' undefined.\n"
        "Package demo Warning: package option conflict."
    )
    assert {item.code for item in parsed.warnings} == {
        "overfull_box", "underfull_box", "missing_glyph", "missing_font", "latex_warning",
    }


def test_child_environment_does_not_inherit_secrets_or_tex_user_configuration(monkeypatch, tmp_path):
    monkeypatch.setenv("GEMINI_API_KEY", "do-not-pass")
    monkeypatch.setenv("TEXINPUTS", "C:/attacker/tex")
    env = compiler_module._compiler_environment(tmp_path, [Path("latexmk")])
    assert "GEMINI_API_KEY" not in env and "TEXINPUTS" not in env
    assert env["HOME"] == str(tmp_path) and str(Path("latexmk").resolve().parent) in env["PATH"]


@pytest.mark.parametrize("template_id,document_type", [
    ("general-research-paper", "research_paper"),
    ("ieee-conference", "ieee_research_paper"),
    ("technical-report", "technical_report"),
    ("literature-review", "literature_review"),
])
def test_real_template_compilation_when_a_distribution_is_installed(template_id, document_type):
    config = CompilationConfig(backend="latexmk")
    if not check_compiler_available(config).available:
        config = CompilationConfig(backend="pdflatex")
    if not check_compiler_available(config).available:
        pytest.skip("No explicitly selected LaTeX compiler is installed on this test host")
    document = document_for(document_type)
    rendered = rendered_source(document)
    assert rendered.template_id == template_id
    result = PDFCompiler(config).compile_document(rendered)
    assert result.status == "succeeded", result.errors
    assert result.artifact_bytes and result.page_count
