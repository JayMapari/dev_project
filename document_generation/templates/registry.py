"""Discover templates only from application-controlled template roots."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml
from jinja2 import Environment, StrictUndefined, meta, nodes
from jinja2.sandbox import SandboxedEnvironment
from pydantic import ValidationError

from document_generation.templates.metadata import TemplateMetadata


class TemplateRegistryError(ValueError):
    pass


@dataclass(frozen=True)
class TemplateDiscoveryIssue:
    code: str
    message: str
    template_name: str | None = None


class TemplateRegistry:
    """Load metadata and source from a trusted package directory; no user templates."""
    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root or Path(__file__).with_name("builtin")).resolve()
        self._metadata: dict[str, TemplateMetadata] = {}
        self._sources: dict[str, str] = {}
        self.issues: list[TemplateDiscoveryIssue] = []
        self._discover()

    def _discover(self) -> None:
        self._metadata.clear(); self._sources.clear(); self.issues.clear()
        if not self.root.is_dir():
            raise TemplateRegistryError("Trusted template directory is missing")
        for folder in sorted(self.root.iterdir(), key=lambda p: p.name):
            if folder.is_symlink() or not folder.is_dir():
                continue
            try:
                meta_path, = list(folder.glob("template.yaml"))
                raw = yaml.safe_load(meta_path.read_text(encoding="utf-8"))
                metadata = TemplateMetadata.model_validate(raw)
                if metadata.template_id in self._metadata:
                    raise TemplateRegistryError(f"Duplicate template ID: {metadata.template_id}")
                source_path = folder / metadata.template_file
                if source_path.is_symlink() or source_path.resolve().parent != folder.resolve():
                    raise TemplateRegistryError("Template source must be a regular file inside its template directory")
                source = source_path.read_text(encoding="utf-8")
                self._validate_source(source, metadata.template_id)
                # Compile at discovery so syntax/undefined failures are found before requests.
                SandboxedEnvironment(undefined=StrictUndefined, autoescape=False).from_string(source)
                self._metadata[metadata.template_id] = metadata
                self._sources[metadata.template_id] = source
            except (OSError, ValueError, yaml.YAMLError, ValidationError, TypeError) as exc:
                self.issues.append(TemplateDiscoveryIssue("invalid-template", "A bundled template failed validation.", folder.name))

    @staticmethod
    def _validate_source(source: str, template_id: str) -> None:
        ast = Environment().parse(source)
        forbidden = (nodes.Include, nodes.Extends, nodes.Import, nodes.FromImport)
        if any(isinstance(node, forbidden) for node in ast.find_all(nodes.Node)):
            raise TemplateRegistryError(f"Template {template_id!r} uses an unsafe include/import/extends")

    def list_templates(self) -> list[TemplateMetadata]:
        return sorted(self._metadata.values(), key=lambda item: item.template_id)

    def get(self, template_id: str) -> TemplateMetadata:
        try: return self._metadata[template_id]
        except KeyError as exc: raise TemplateRegistryError(f"Unknown template ID: {template_id!r}") from exc

    def source(self, template_id: str) -> str:
        self.get(template_id)
        return self._sources[template_id]

    def reload(self) -> list[TemplateMetadata]:
        self._discover()
        return self.list_templates()
