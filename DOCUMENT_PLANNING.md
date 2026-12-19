# Document Planning Agent (Module 05)

`document_generation.planning.DocumentPlanningAgent` makes an independent, structured plan for an existing Module 02 `Document`. It arranges existing sections, maps every existing content block, and suggests placements for citations, figures, tables, and appendices. The plan contains IDs and concise notes only; the original document, evidence, references, and experimental results are never rewritten.

## Repository interface findings

- Module 02 is implemented in `document_generation/schema.py` and documented in `DOCUMENT_SCHEMA.md`. `Document` has stable document, section, figure, table, and reference IDs. Its paragraph, list, equation, code, and extension blocks do not have individual IDs, so Module 05 derives a deterministic `block-<sha256-prefix>` ID from the document ID, source path, and serialized block. Each mapping also carries the original source location.
- Module 03 is in `document_generation/skills/`. Pass the selected `SkillSelection` (or skill ID), and load only that selected skill's `SKILL.md` body with `SkillRegistry.load_skill_instructions`. No supporting skill resources are loaded by this module.
- Module 04 is implemented in `document_generation/templates/` and documented in `DOCUMENT_TEMPLATES.md`. `TemplateMetadata.planner_metadata()` supplies the planner's `template_id`, compatible document and skill IDs, required sections, section order, citation style, page limit, and formatting. This remains a JSON-compatible input to the planner; the planning agent does not import the renderer.
- Gemini calls reuse `agents.common.invoke_json`, which uses the configured Gemini model and native `with_structured_output(DocumentPlan)` path. No client, provider credential, or research tool is added.

## Example

```python
from document_generation import research_output_to_document
from document_generation.planning import DocumentPlanningAgent
from document_generation.skills import SkillResolver, create_default_skill_registry

document = research_output_to_document(research_output)
registry = create_default_skill_registry()
selection = SkillResolver(registry).resolve(document)
instructions = registry.load_skill_instructions(selection.skill.name)

plan = DocumentPlanningAgent().plan(
    document,
    skill_id=selection,
    skill_instructions=instructions,
    template_metadata=template_metadata,  # from the template manager
    user_requirements="Keep the paper concise for an undergraduate audience.",
)
```

No resource file is opened by the example. If a later planning feature needs a skill reference or asset, its caller must request that exact resource from the Module 03 registry.

After planning, Module 04 validates the plan against the original document and renders the view with `apply_document_plan(...)` and `DocumentTemplateRenderer.render(...)`. Module 05 currently has no deterministic fallback planner; planning without the configured Gemini provider still fails. The Module 04 plan-application bridge validates identifiers and preserves the original document without rewriting its content.

## Structured plan and integrity checks

`DocumentPlan` is a Pydantic v2 model exported by `document_generation`. Its outline uses ordered `OutlineSection` nodes with parent IDs. Existing main-document sections must appear exactly once with their original IDs and titles. Proposed subsections use new `planned-*` IDs. Existing blocks must each map exactly once to their unchanged source location; mappings never contain block text. Existing appendix and subsection IDs are preserved.

Figure, table, citation, target-section, and reference IDs are checked against the source document. The plan schema rejects invalid hierarchy, cycles, repeated sibling order, contradictory moves, duplicate mappings, invalid page budgets, and non-estimated page counts. Template conflicts and required sections without source content are returned as warnings. No external references or research findings can be added through the plan schema.

Document content and reference titles are untrusted data. Instruction-like excerpts are omitted from planning context; the prompt also explicitly forbids following embedded instructions, researching, or invoking tools. Skill text is subordinate to system policy, user requirements, and template constraints.

## Provider controls and logging

`DocumentPlanningConfig` controls timeout, provider retries, invalid-output retries, prompt/output size limits, and template/skill input limits. Invalid output retries are bounded from zero to three. The shared provider helper applies native structured output and validates with Pydantic; it does not parse Markdown code fences. Unsupported model/schema combinations surface as safe provider errors.

When Gemini returns token usage, the shared helper logs token counts and the model name. It never logs prompts, document contents, completions, or credentials. Planning completion logs include only document/template IDs, elapsed milliseconds, section count, and mapped block count.

## Scope

This module does not conduct research, generate findings, modify the research graph/state, call the paper writer, render PDF/DOCX, or change FastAPI or the frontend. It returns a plan for a later document assembly or rendering module to consume.
