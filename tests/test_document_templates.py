"""Template registry, safety, planning compatibility, and source-generation tests."""
from __future__ import annotations

import pytest

from document_generation import DocumentTemplateRenderer, TemplateRegistry, TemplateResolver, apply_document_plan, research_output_to_document
from document_generation.planning import DocumentPlanningAgent
from document_generation.planning_schema import DocumentPlan
from document_generation.skills import SkillResolver, create_default_skill_registry
from document_generation.templates import TemplateCompatibilityError, TemplateRenderError, UnsupportedContentBlockError, latex_escape
from document_generation.templates.renderer import _block_records
from document_generation.templates.registry import TemplateRegistryError


def test_all_bundled_templates_are_discovered_and_resolve_deterministically():
    registry = TemplateRegistry()
    assert {item.template_id for item in registry.list_templates()} == {
        "general-research-paper", "ieee-conference", "technical-report", "literature-review",
    }
    doc = research_output_to_document({"output_format":"ieee_paper","user_query":"A paper", "final_paper": {
        "document_type":"ieee_style_research_paper_draft", "title":"A paper",
        "sections":[{"title":"Introduction","content":"Source [1]."}],
        "references":[{"title":"Existing source","url":"https://example.org/source"}],
    }})
    skill = SkillResolver(create_default_skill_registry()).resolve(doc)
    assert skill.skill.name == "ieee-conference-paper"
    assert TemplateResolver(registry).resolve(doc, skill_id=skill.skill.name).template_id == "ieee-conference"


def test_planning_to_latex_pipeline_preserves_source_and_uses_mocked_llm():
    registry = TemplateRegistry()
    source = {"output_format":"ieee_paper","user_query":"AI agents in workplaces", "paper_details":{"author_name":"Student"},
        "final_paper":{"document_type":"ieee_style_research_paper_draft","title":"AI Agents",
            "abstract":"A short summary.","sections":[{"title":"Introduction","content":"Evidence supports a result [1]."}],
            "references":[{"title":"Existing paper","url":"https://example.org/paper","author":"A. Author","published_date":"2024"}]}}
    document = research_output_to_document(source, document_id="pipeline-doc")
    skills = create_default_skill_registry()
    selection = SkillResolver(skills).resolve(document)
    instructions = skills.load_skill_instructions(selection.skill.name)
    template = TemplateResolver(registry).resolve(document, skill_id=selection.skill.name)
    records = _block_records(document)
    plan_payload = {
        "document_id": document.metadata.document_id, "selected_skill_id": selection.skill.name,
        "selected_template_id": template.template_id, "objective":"Structure the supplied paper.", "target_audience":"College readers",
        "outline":[{"outline_id":s.section_id,"existing_section_id":s.section_id,"title":s.title,"order":i}
                   for i,s in enumerate(document.content.sections, 1)],
        "content_block_mappings":[{"block_id":r.block_id,"source_location":r.source_location} for r in records],
        "appendix_organization":[],
    }
    calls=[]
    def fake_llm(prompt, schema, **kwargs):
        calls.append((schema,kwargs))
        return schema.model_validate(plan_payload)
    plan = DocumentPlanningAgent(generator=fake_llm).plan(
        document, skill_id=selection, skill_instructions=instructions,
        template_metadata=template.planner_metadata(),
    )
    original_json = document.model_dump_json()
    applied = apply_document_plan(document, plan, template, skill_id=selection.skill.name)
    rendered = DocumentTemplateRenderer(registry).render(applied, template)
    assert calls and calls[0][0] is DocumentPlan
    assert "\\documentclass[conference]{IEEEtran}" in rendered.latex
    assert "[1]" in rendered.latex and "\\bibitem{ref1}" in rendered.latex
    assert rendered.reference_ids == ("ref-0001",)
    assert document.model_dump_json() == original_json


def test_latex_escaping_and_equation_command_rejection():
    assert r"\%" in latex_escape("50%") and r"\_" in latex_escape("a_b")
    renderer = DocumentTemplateRenderer()
    document = _doc({"type":"paragraph","text":r"\input{private}. 50%"})
    source = renderer.render(document, "general-research-paper").latex
    assert r"\input{private}" not in source
    assert r"\textbackslash{}input\{private\}" in source
    assert r"50\%" in source


def test_citations_without_inline_numeric_markers_are_rendered_from_reference_ids():
    from document_generation import Document
    document = Document.model_validate({"metadata":{"document_id":"cite-doc","title":"Citations","document_type":"research_paper"},
        "content":{"sections":[{"section_id":"sec-cite","title":"Evidence","content_blocks":[
            {"type":"paragraph","text":"A source-backed claim.","citations":[{"reference_ids":["ref-a"]}]}]}],
            "references":[{"reference_id":"ref-a","title":"Source A"}]}})
    output = DocumentTemplateRenderer().render(document,"general-research-paper").latex
    assert r"\cite{ref1}" in output and r"\bibitem{ref1}" in output


def _doc(block, doc_type="research_paper"):
    from document_generation import Document
    return Document.model_validate({"metadata":{"document_id":"safe-doc","title":"A % title","document_type":doc_type},
        "content":{"sections":[{"section_id":"sec-a","title":"Introduction","content_blocks":[block]}]}})


def test_unsafe_equation_and_extension_blocks_fail_explicitly():
    registry=TemplateRegistry(); renderer=DocumentTemplateRenderer(registry)
    equation_doc=_doc({"type":"equation","equation":r"\input{secret}"})
    with pytest.raises(TemplateRenderError, match="commands are disabled"):
        renderer.render(equation_doc,"general-research-paper")
    extension_doc=_doc({"type":"extension","extension_type":"chart","data":{"x":1}})
    with pytest.raises(UnsupportedContentBlockError): renderer.render(extension_doc,"general-research-paper")


def test_figure_paths_and_ieee_restrictions_are_enforced():
    from document_generation import FormattingConfig
    doc=_doc({"type":"figure","figure_id":"fig-a","caption":"Caption","asset_ref":"asset-a"})
    renderer=DocumentTemplateRenderer()
    with pytest.raises(TemplateRenderError, match="safe relative paths"):
        renderer.render(doc,"general-research-paper",asset_paths={"asset-a":"../secret.png"})
    ieee=_doc({"type":"paragraph","text":"safe"},"ieee_research_paper")
    ieee.formatting=FormattingConfig(template_id="ieee-conference",columns=1)
    with pytest.raises(TemplateCompatibilityError): renderer.render(ieee,"ieee-conference")


def test_registry_rejects_unsafe_template_includes(tmp_path):
    folder=tmp_path/"bad"; folder.mkdir()
    (folder/"template.yaml").write_text("template_id: bad-template\nname: Bad\ndescription: Bad template\ncompatible_document_types: [research_paper]\ncompatible_skill_ids: [general-research-paper]\ntemplate_file: bad.tex.j2\n",encoding="utf-8")
    (folder/"bad.tex.j2").write_text("{% include user_path %}",encoding="utf-8")
    registry=TemplateRegistry(tmp_path)
    assert not registry.list_templates() and registry.issues

