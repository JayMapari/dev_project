"""Apply validated structural plans and render safe LaTeX source."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
from collections import defaultdict
from dataclasses import dataclass
from typing import Mapping

from jinja2 import StrictUndefined
from jinja2.sandbox import SandboxedEnvironment
from pydantic import BaseModel

from document_generation.planning_schema import DocumentPlan
from document_generation.schema import (
    Appendix, CodeBlock, Document, EquationBlock, ExtensionBlock, FigureBlock, FormattingConfig,
    FormattingOverrides, ListBlock, ParagraphBlock, Section, TableBlock,
)
from document_generation.templates.metadata import TemplateMetadata
from document_generation.templates.registry import TemplateRegistry


class TemplateRenderError(ValueError):
    """The document, plan, or assets cannot safely be rendered by this template."""


class TemplateCompatibilityError(TemplateRenderError):
    pass


class UnsupportedContentBlockError(TemplateRenderError):
    pass


_LATEX_ESCAPES = {
    "\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "$": r"\$", "&": r"\&",
    "#": r"\#", "%": r"\%", "_": r"\_", "^": r"\textasciicircum{}", "~": r"\textasciitilde{}",
}


def latex_escape(value: str) -> str:
    """Escape untrusted plain text; it is never interpreted as a LaTeX command."""
    return "".join(_LATEX_ESCAPES.get(char, char) for char in str(value))


@dataclass(frozen=True)
class _BlockRecord:
    block_id: str
    source_location: str
    block: object
    section_id: str | None


@dataclass(frozen=True)
class AppliedDocumentPlan:
    """A validated layout view. The original document and all evidence stay unchanged."""
    document: Document
    plan: DocumentPlan
    block_records: tuple[_BlockRecord, ...]


@dataclass(frozen=True)
class RenderedDocument:
    document_id: str
    template_id: str
    latex: str
    reference_ids: tuple[str, ...]
    template_version: str = "1.0"
    asset_manifest: tuple[tuple[str, str], ...] = ()
    warnings: tuple[str, ...] = ()
    source_integrity: str = ""


def _render_signing_key() -> bytes:
    configured = os.environ.get("DOCUMENT_RENDER_SIGNING_KEY", "")
    if not configured:
        return secrets.token_bytes(32)
    if len(configured.encode("utf-8")) < 32:
        raise RuntimeError("DOCUMENT_RENDER_SIGNING_KEY must contain at least 32 bytes")
    return configured.encode("utf-8")


_RENDER_SIGNING_KEY = _render_signing_key()


def _render_signature(document_id: str, template_id: str, template_version: str, latex: str,
                      reference_ids: tuple[str, ...], asset_manifest: tuple[tuple[str, str], ...]) -> str:
    payload = json.dumps([document_id, template_id, template_version, latex, reference_ids, asset_manifest],
                         ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hmac.new(_RENDER_SIGNING_KEY, payload, hashlib.sha256).hexdigest()


def verify_rendered_document(result: RenderedDocument) -> bool:
    """Verify the immutable Module 04 render result before compilation."""
    if not isinstance(result, RenderedDocument) or not result.source_integrity:
        return False
    expected = _render_signature(result.document_id, result.template_id, result.template_version,
                                 result.latex, result.reference_ids, result.asset_manifest)
    return hmac.compare_digest(result.source_integrity, expected)


def _block_records(document: Document) -> list[_BlockRecord]:
    records: list[_BlockRecord] = []

    def add(block, path, section_id=None):
        serialized = json.dumps(block.model_dump(mode="json", exclude_none=False), sort_keys=True,
                                ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        stable = f"{document.metadata.document_id}\0{path}\0{serialized}"
        identifier = "block-" + hashlib.sha256(stable.encode("utf-8")).hexdigest()[:24]
        records.append(_BlockRecord(identifier, path, block, section_id))

    def walk(section: Section, container: str):
        for index, block in enumerate(section.content_blocks):
            add(block, f"{container}/section:{section.section_id}/content_blocks[{index}]", section.section_id)
        for child in section.subsections:
            walk(child, container)

    for index, block in enumerate(document.content.abstract):
        add(block, f"content/abstract[{index}]")
    for index, section in enumerate(document.content.sections, 1):
        walk(section, "content")
    for appendix in document.content.appendices:
        container = f"content/appendix:{appendix.appendix_id}"
        for index, block in enumerate(appendix.content_blocks):
            add(block, f"{container}/content_blocks[{index}]")
        for section in appendix.subsections:
            walk(section, container)
    return records


def apply_document_plan(
    document: Document,
    plan: DocumentPlan,
    template: TemplateMetadata,
    *,
    skill_id: str | None = None,
) -> AppliedDocumentPlan:
    """Validate every plan reference and create a render view without editing source content."""
    if plan.document_id != document.metadata.document_id:
        raise TemplateRenderError("Plan document_id does not match the source document")
    if document.metadata.document_type.casefold() not in {value.casefold() for value in template.compatible_document_types}:
        raise TemplateCompatibilityError("Template is incompatible with the document type")
    if plan.selected_template_id != template.template_id:
        raise TemplateCompatibilityError("Plan selected_template_id does not match the renderer template")
    if skill_id and plan.selected_skill_id != skill_id:
        raise TemplateCompatibilityError("Plan selected_skill_id does not match the selected skill")
    if plan.selected_skill_id.casefold() not in {value.casefold() for value in template.compatible_skill_ids}:
        raise TemplateCompatibilityError("Selected skill is not compatible with the template")
    records = _block_records(document)
    expected = {item.block_id: item.source_location for item in records}
    mappings = {item.block_id: item.source_location for item in plan.content_block_mappings}
    if mappings != expected:
        raise TemplateRenderError("Plan must preserve the exact source location of every content block")
    all_sections = {section.section_id for root in document.content.sections for section in _walk_sections(root)}
    section_titles = {section.section_id: section.title for root in document.content.sections for section in _walk_sections(root)}
    existing_outline_ids = {item.existing_section_id for item in plan.outline if item.existing_section_id is not None}
    if existing_outline_ids != all_sections:
        raise TemplateRenderError("Plan outline must contain every existing main-document section exactly once")
    outline_ids = {item.outline_id for item in plan.outline}
    for node in plan.outline:
        if node.existing_section_id:
            if node.outline_id != node.existing_section_id or node.title != section_titles[node.existing_section_id]:
                raise TemplateRenderError("Plan cannot rename or replace an existing section")
        elif not node.outline_id.startswith("planned-"):
            raise TemplateRenderError("New plan sections must use planned-* identifiers")
    if any(node.parent_outline_id not in outline_ids for node in plan.outline if node.parent_outline_id):
        raise TemplateRenderError("A plan section points to a missing parent")
    if any(item.target_outline_id not in outline_ids for item in plan.content_block_mappings if item.target_outline_id):
        raise TemplateRenderError("A content mapping targets a missing outline node")
    references = {item.reference_id for item in document.content.references}
    block_ids = set(expected)
    if any(not set(item.reference_ids).issubset(references) for item in plan.citation_placements):
        raise TemplateRenderError("A citation placement refers to a missing source reference")
    if any(item.target_outline_id is not None and item.target_outline_id not in outline_ids for item in plan.citation_placements):
        raise TemplateRenderError("A citation placement targets a missing outline node")
    if any(item.block_id is not None and item.block_id not in block_ids for item in plan.citation_placements):
        raise TemplateRenderError("A citation placement refers to a missing content block")
    figure_ids = {r.block.figure_id for r in records if isinstance(r.block, FigureBlock)}
    table_ids = {r.block.table_id for r in records if isinstance(r.block, TableBlock)}
    if any(item.figure_id not in figure_ids or item.target_outline_id not in outline_ids for item in plan.figure_placements):
        raise TemplateRenderError("A figure placement refers to a missing figure or outline node")
    if any(item.table_id not in table_ids or item.target_outline_id not in outline_ids for item in plan.table_placements):
        raise TemplateRenderError("A table placement refers to a missing table or outline node")
    appendix_ids = {item.appendix_id for item in document.content.appendices}
    if {item.appendix_id for item in plan.appendix_organization} != appendix_ids:
        raise TemplateRenderError("Plan appendix organization must preserve every appendix ID")
    for appendix_plan in plan.appendix_organization:
        appendix = next(item for item in document.content.appendices if item.appendix_id == appendix_plan.appendix_id)
        appendix_sections = {section.section_id: section for root in appendix.subsections for section in _walk_sections(root)}
        section_ids = set(appendix_sections)
        if {item.section_id for item in appendix_plan.subsections} != section_ids:
            raise TemplateRenderError("Plan appendix organization must preserve all appendix subsection IDs")
        if any(item.title != appendix_sections[item.section_id].title for item in appendix_plan.subsections):
            raise TemplateRenderError("Plan cannot rename an existing appendix subsection")
    return AppliedDocumentPlan(document, plan, tuple(records))


def _walk_sections(section: Section):
    yield section
    for child in section.subsections:
        yield from _walk_sections(child)


class DocumentTemplateRenderer:
    def __init__(self, registry: TemplateRegistry | None = None) -> None:
        self.registry = registry or TemplateRegistry()
        self._environment = SandboxedEnvironment(undefined=StrictUndefined, autoescape=False)

    def render(
        self,
        document: Document | AppliedDocumentPlan,
        template: TemplateMetadata | str | None = None,
        *,
        plan: DocumentPlan | None = None,
        skill_id: str | None = None,
        asset_paths: Mapping[str, str] | None = None,
        formatting_overrides: FormattingOverrides | None = None,
    ) -> RenderedDocument:
        if isinstance(document, AppliedDocumentPlan):
            applied = document
            document = applied.document
            plan = applied.plan
        else:
            applied = None
        if template is None:
            from document_generation.templates.resolver import TemplateResolver
            metadata = TemplateResolver(self.registry).resolve(document, skill_id=skill_id)
        elif isinstance(template, str):
            metadata = self.registry.get(template)
        else:
            metadata = template
        trusted_metadata = self.registry.get(metadata.template_id)
        if metadata != trusted_metadata:
            raise TemplateRenderError("Template metadata must come from the application registry")
        metadata = trusted_metadata
        if document.metadata.document_type.casefold() not in {v.casefold() for v in metadata.compatible_document_types}:
            raise TemplateCompatibilityError(f"Template {metadata.template_id!r} does not support this document type")
        if skill_id and skill_id.casefold() not in {v.casefold() for v in metadata.compatible_skill_ids}:
            raise TemplateCompatibilityError(f"Template {metadata.template_id!r} does not support skill {skill_id!r}")
        if metadata.template_id not in {item.template_id for item in self.registry.list_templates()}:
            raise TemplateRenderError("Only application-registered templates may be rendered")
        if plan is not None:
            applied = applied or apply_document_plan(document, plan, metadata, skill_id=skill_id)
        records = list(applied.block_records) if applied else _block_records(document)
        by_id = {item.block_id: item for item in records}
        for record in records:
            if getattr(record.block, "type", "") not in metadata.supported_content_types:
                raise UnsupportedContentBlockError(f"Template {metadata.template_id!r} does not support content block type {getattr(record.block, 'type', '?')!r}")
        formatting = self._resolve_formatting(document, metadata, formatting_overrides)
        if formatting.citation_style != metadata.citation_style:
            raise TemplateCompatibilityError(f"Template {metadata.template_id!r} requires {metadata.citation_style!r} citations")
        if metadata.template_id == "ieee-conference" and (
            formatting.columns != 2 or formatting.page_size != "Letter" or formatting.orientation != "portrait" or formatting.font_size_pt != 10
            or formatting.line_spacing != metadata.formatting.line_spacing
            or formatting.font_family.casefold() != metadata.formatting.font_family.casefold()
            or formatting.margins != metadata.formatting.as_document_formatting(metadata.template_id).margins
        ):
            raise TemplateCompatibilityError("IEEE conference source requires its bundled two-column, Letter, 10 pt, numeric-citation formatting")
        if metadata.template_id != "ieee-conference" and formatting.columns != 1:
            raise TemplateCompatibilityError("This template supports one column; select the IEEE conference template for two-column layout")
        if formatting.page_numbering.position != "bottom-center":
            raise TemplateCompatibilityError("The current templates support page numbers centered at the bottom only")
        if formatting.header.enabled or formatting.footer.enabled:
            raise TemplateCompatibilityError("Custom headers and footers are not yet supported by the bundled templates")
        font_packages = {
            "times new roman": r"\usepackage{mathptmx}",
            "computer modern": "",
            "latin modern": r"\usepackage{lmodern}",
            "helvetica": r"\usepackage{helvet}\renewcommand{\familydefault}{\sfdefault}",
        }
        if metadata.template_id != "ieee-conference" and formatting.font_family.casefold() not in font_packages:
            raise TemplateCompatibilityError(f"Font family {formatting.font_family!r} is not supported by the bundled templates")

        ref_numbers = {ref.reference_id: index for index, ref in enumerate(document.content.references, 1)}
        safe_assets = dict(asset_paths or {})
        mapping_by_block = {item.block_id: item for item in plan.content_block_mappings} if plan else {}
        figure_targets = {item.figure_id: item.target_outline_id for item in plan.figure_placements} if plan else {}
        table_targets = {item.table_id: item.target_outline_id for item in plan.table_placements} if plan else {}
        placed: dict[str, list[tuple[int, str]]] = defaultdict(list)
        appendix_destinations: dict[str, list[tuple[int, str]]] = defaultdict(list)
        abstract_parts: list[str] = []
        for order, record in enumerate(records):
            path = record.source_location
            if path.startswith("content/abstract["):
                dest = "abstract"
            elif "/appendix:" in path:
                match = re.search(r"/appendix:([^/]+)", path)
                subsection = re.search(r"/section:([^/]+)/content_blocks", path)
                dest = subsection.group(1) if subsection else (f"appendix:{match.group(1)}" if match else "appendix")
            else:
                dest = record.section_id or "abstract"
            move = mapping_by_block.get(record.block_id)
            if move and move.placement == "reassign": dest = move.target_outline_id
            block = record.block
            if isinstance(block, FigureBlock) and block.figure_id in figure_targets: dest = figure_targets[block.figure_id]
            if isinstance(block, TableBlock) and block.table_id in table_targets: dest = table_targets[block.table_id]
            rendered = self._render_block(block, ref_numbers, safe_assets)
            if dest == "abstract": abstract_parts.append(rendered)
            elif dest.startswith("appendix:"): appendix_destinations[dest.split(":", 1)[1]].append((order, rendered))
            else: placed[dest].append((order, rendered))

        if plan:
            nodes_by_parent: dict[str | None, list] = defaultdict(list)
            for node in plan.outline: nodes_by_parent[node.parent_outline_id].append(node)
            for nodes in nodes_by_parent.values(): nodes.sort(key=lambda item: item.order)
            section_lines = self._planned_sections(None, nodes_by_parent, placed, metadata.template_id)
        else:
            section_lines = []
            def original_sections(items, depth=0):
                for section in items:
                    body = "".join(value for _, value in sorted(placed.get(section.section_id, [])))
                    section_lines.append(self._heading(section.title, depth, metadata.template_id) + body)
                    original_sections(section.subsections, depth+1)
            original_sections(document.content.sections)

        appendix_lines = self._appendices(document.content.appendices, appendix_destinations, placed, metadata.template_id, plan)
        authors = self._authors(document, metadata.template_id)
        keywords = ", ".join(latex_escape(value) for value in document.metadata.keywords)
        asset_manifest = tuple(sorted(
            (record.block.asset_ref, safe_assets[record.block.asset_ref])
            for record in records if isinstance(record.block, FigureBlock) and record.block.asset_ref in safe_assets
        ))
        reference_rows = [
            {"number": number, "text": latex_escape(self._reference_text(reference))}
            for number, reference in enumerate(document.content.references, 1)
        ]
        margins = formatting.margins
        paper_option = {"A3":"a3paper", "A4":"a4paper", "A5":"a5paper", "Letter":"letterpaper", "Legal":"legalpaper"}[formatting.page_size]
        geometry = ",".join((paper_option, formatting.orientation, f"top={margins.top_pt:g}pt", f"right={margins.right_pt:g}pt", f"bottom={margins.bottom_pt:g}pt", f"left={margins.left_pt:g}pt"))
        source = self.registry.source(metadata.template_id)
        # Context contains only strings, integers, and lists built by this renderer; no source objects/callables.
        output = self._environment.from_string(source).render({
            "title": latex_escape(document.metadata.title), "subtitle": latex_escape(document.metadata.subtitle or ""),
            "authors": authors, "keywords": keywords,
            "abstract": "\n".join(abstract_parts), "sections": section_lines,
            "appendices": appendix_lines, "references": reference_rows,
            "font_size_pt": f"{formatting.font_size_pt:g}", "paper_option": paper_option,
            "orientation_option": formatting.orientation, "geometry_options": geometry,
            "line_spacing": f"{formatting.line_spacing:g}",
            "font_package": "" if metadata.template_id == "ieee-conference" else font_packages[formatting.font_family.casefold()],
            "page_numbering": formatting.page_numbering.enabled,
            "page_start": formatting.page_numbering.start_at,
        })
        reference_ids = tuple(ref.reference_id for ref in document.content.references)
        signature = _render_signature(document.metadata.document_id, metadata.template_id,
                                      metadata.template_version, output, reference_ids, asset_manifest)
        return RenderedDocument(document.metadata.document_id, metadata.template_id, output,
                                reference_ids, metadata.template_version, asset_manifest, (), signature)

    @staticmethod
    def _resolve_formatting(document: Document, template: TemplateMetadata, overrides: FormattingOverrides | None) -> FormattingConfig:
        result = template.formatting.as_document_formatting(template.template_id).model_dump(mode="python")
        fields = set(document.formatting.model_fields_set)
        result.update({key: getattr(document.formatting, key) for key in fields})
        if overrides:
            result.update(overrides.model_dump(mode="python", exclude_unset=True))
        result["template_id"] = template.template_id
        return FormattingConfig.model_validate(result)

    def _render_block(self, block, references, assets) -> str:
        citations = getattr(block, "citations", [])
        suffix = self._citation_suffix(citations, references)
        if isinstance(block, ParagraphBlock):
            if re.search(r"\[\s*\d+(?:\s*,\s*\d+)*\s*\]", block.text): suffix = ""
            return latex_escape(block.text) + suffix + self._cross_reference_suffix(block) + "\n\n"
        if isinstance(block, ListBlock):
            env = "enumerate" if block.ordered else "itemize"
            items = "\n".join(r"\item " + latex_escape(item.text) + ("" if re.search(r"\[\s*\d+(?:\s*,\s*\d+)*\s*\]", item.text) else self._citation_suffix(item.citations, references)) + self._cross_reference_suffix(item) for item in block.items)
            return f"\\begin{{{env}}}\n{items}\n\\end{{{env}}}\n"
        if isinstance(block, TableBlock):
            cols = "|".join("l" for _ in block.columns)
            head = " & ".join(latex_escape(value) for value in block.columns) + r" \\ \hline"
            rows = "\n".join(" & ".join(latex_escape(value) for value in row) + r" \\" for row in block.rows)
            caption = f"\\caption{{{latex_escape(block.caption)}}}" if block.caption else ""
            label = f"\\label{{tab:{block.table_id}}}"
            return f"\\begin{{table}}[htbp]\\centering\\begin{{tabular}}{{|{cols}|}}\\hline\n{head}\n{rows}\n\\hline\\end{{tabular}}{caption}{label}{suffix}\\end{{table}}\n"
        if isinstance(block, FigureBlock):
            if not block.asset_ref or block.asset_ref not in assets:
                raise TemplateRenderError(f"Figure {block.figure_id!r} has no application-provided local asset; external URLs are never fetched")
            asset = assets[block.asset_ref]
            if not isinstance(asset, str) or not re.fullmatch(r"[A-Za-z0-9._/-]+", asset) or asset.startswith("/") or ".." in asset.split("/"):
                raise TemplateRenderError("Figure asset paths must be safe relative paths without traversal")
            citation = self._citation_suffix(block.citations, references)
            return f"\\begin{{figure}}[htbp]\\centering\\includegraphics[width=\\linewidth]{{{asset}}}\\caption{{{latex_escape(block.caption)}{citation}}}\\label{{fig:{block.figure_id}}}\\end{{figure}}\n"
        if isinstance(block, EquationBlock):
            if not re.fullmatch(r"[A-Za-z0-9 +\-*/=().,<>\[\]|^_]+", block.equation):
                raise TemplateRenderError("Equation contains unsupported or executable LaTeX syntax; commands are disabled")
            body = f"${block.equation}$" if block.display == "inline" else f"\\begin{{equation*}}{block.equation}\\end{{equation*}}"
            return body + suffix + "\n"
        if isinstance(block, CodeBlock):
            lines = r"\texttt{" + r"}\par\texttt{".join(latex_escape(line) for line in block.code.splitlines()) + "}"
            label = f"\\textit{{{latex_escape(block.language)}}}\\par" if block.language else ""
            return f"\\begin{{quote}}{label}{lines}\\end{{quote}}\n"
        if isinstance(block, ExtensionBlock):
            raise UnsupportedContentBlockError(f"No renderer is registered for extension block {block.extension_type!r}")
        raise UnsupportedContentBlockError(f"No renderer is registered for content block {type(block).__name__!r}")

    @staticmethod
    def _citation_suffix(citations, refs) -> str:
        numbers = []
        for citation in citations:
            for ref_id in citation.reference_ids:
                if ref_id not in refs: raise TemplateRenderError(f"Citation references unknown source ID {ref_id!r}")
                if refs[ref_id] not in numbers: numbers.append(refs[ref_id])
        return "" if not numbers else r"\cite{" + ",".join(f"ref{value}" for value in numbers) + "}"

    @staticmethod
    def _cross_reference_suffix(block) -> str:
        figures = getattr(block, "figure_refs", [])
        tables = getattr(block, "table_refs", [])
        refs = [rf"Fig.~\ref{{fig:{value}}}" for value in figures]
        refs.extend(rf"Table~\ref{{tab:{value}}}" for value in tables)
        return " (" + ", ".join(refs) + ")" if refs else ""

    @staticmethod
    def _authors(document: Document, template_id: str) -> str:
        values = []
        for author in document.authors:
            name = latex_escape(author.name)
            affiliation = latex_escape(author.affiliation or "")
            email = latex_escape(author.email or "")
            details = r"\\".join(value for value in (affiliation, email) if value)
            if template_id == "ieee-conference":
                block = rf"\IEEEauthorblockN{{{name}}}"
                if details: block += rf"\IEEEauthorblockA{{{details}}}"
            else:
                block = name + (rf"\\{details}" if details else "")
            values.append(block)
        return ("\\and\n" if template_id == "ieee-conference" else r" \and ").join(values)

    @staticmethod
    def _heading(title: str, depth: int, template_id: str) -> str:
        if template_id == "technical-report": commands = ("chapter", "section", "subsection", "subsubsection")
        else: commands = ("section", "subsection", "subsubsection", "paragraph")
        command = commands[min(depth, len(commands)-1)]
        return f"\\{command}{{{latex_escape(title)}}}\n"

    def _planned_sections(self, parent, nodes_by_parent, placed, template_id, depth=0):
        result = []
        for node in nodes_by_parent.get(parent, []):
            body = "".join(value for _, value in sorted(placed.get(node.outline_id, [])))
            result.append(self._heading(node.title, depth, template_id) + body)
            result.extend(self._planned_sections(node.outline_id, nodes_by_parent, placed, template_id, depth+1))
        return result

    def _appendices(self, appendices: list[Appendix], appendix_blocks, placed, template_id, plan):
        if plan:
            order = {item.appendix_id: item.order for item in plan.appendix_organization}
            appendices = sorted(appendices, key=lambda item: order[item.appendix_id])
        result = []
        for appendix in appendices:
            parts = [value for _, value in sorted(appendix_blocks.get(appendix.appendix_id, []))]
            planned = next((item for item in plan.appendix_organization if item.appendix_id == appendix.appendix_id), None) if plan else None
            section_by_id = {section.section_id: section for root in appendix.subsections for section in _walk_sections(root)}
            if planned:
                plan_by_parent: dict[str | None, list] = defaultdict(list)
                for node in planned.subsections: plan_by_parent[node.parent_section_id].append(node)
                for children in plan_by_parent.values(): children.sort(key=lambda item: item.order)
                def visit_planned(parent_id=None, depth=0):
                    for node in plan_by_parent.get(parent_id, []):
                        section = section_by_id[node.section_id]
                        parts.append(self._heading(node.title, depth, template_id))
                        parts.extend(value for _, value in sorted(placed.get(section.section_id, [])))
                        visit_planned(node.section_id, depth + 1)
                visit_planned()
            else:
                def visit(section, depth=0):
                    parts.append(self._heading(section.title, depth, template_id))
                    parts.extend(value for _, value in sorted(placed.get(section.section_id, [])))
                    for child in section.subsections: visit(child, depth + 1)
                for section in appendix.subsections: visit(section)
            result.append({"title": latex_escape(appendix.title), "body": "".join(parts)})
        return result

    @staticmethod
    def _reference_text(reference) -> str:
        fields = []
        if reference.authors: fields.append(", ".join(author.name for author in reference.authors))
        if reference.title: fields.append(f'"{reference.title}"')
        if reference.publisher_or_journal: fields.append(reference.publisher_or_journal)
        if reference.publication_year: fields.append(str(reference.publication_year))
        if reference.doi: fields.append(f"doi: {reference.doi}")
        if reference.source_url: fields.append(str(reference.source_url))
        return ". ".join(fields) or "Bibliographic details not supplied."
