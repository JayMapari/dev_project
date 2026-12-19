# Document Skills (Module 03)

`document_generation.skills` provides a local Agent Skills registry for the Module 02 `Document` schema. It discovers metadata and resolves skills without an LLM, changes no research workflow or API, and does not render documents or execute skill resources.

## Layout and standard

Each skill is a directory containing `SKILL.md` with YAML frontmatter followed by Markdown instructions. Optional `references/`, `scripts/`, and `assets/` directories hold files loaded only by explicit calls. The format follows the [Agent Skills specification](https://agentskills.io/specification): required `name` and `description`, optional `license`, `compatibility`, and string-to-string `metadata`; the experimental `allowed-tools` field is parsed for format compatibility but does not grant or execute tools.

Application-specific document mappings live in `skills/config.py`, not in skill metadata. Bundled skills are in `document_generation/skills/definitions/`:

- `general-research-paper`
- `ieee-conference-paper`
- `technical-report`
- `literature-review`

The instructions require use of supplied evidence and references, prohibit invented academic facts or citations, and defer venue-specific formatting rules to the supplied template or author kit.

## Public interfaces

```python
from document_generation import research_output_to_document
from document_generation.skills import (
    SkillResolver,
    create_default_skill_registry,
)

document = research_output_to_document(research_payload)
registry = create_default_skill_registry()
selection = SkillResolver(registry).resolve(document)
metadata = selection.skill                 # level 1: metadata
instructions = registry.load_skill_instructions(metadata.name)  # level 2: selected skill body
resources = registry.list_skill_resources(metadata.name)        # level 3: names and sizes only
# Load a specific resource only when needed:
# content = registry.load_skill_resource(metadata.name, "references/format-notes.md")
```

`SkillRegistry(skill_dirs)` accepts one trusted skills directory or multiple roots. `discover()` and `list_skills()` return Pydantic `SkillMetadata` values only. `get_skill_metadata(name)` reads no body. `load_skill_instructions(name)` returns Markdown text for a selected skill. `list_skill_resources(name)` enumerates the optional resource folders without reading file contents. `load_skill_resource(name, relative_path)` returns bytes for one explicitly requested resource.

The resolver reads `Document.metadata.document_type` and `Document.formatting.template_id`. Selection order is explicit skill, recognized template, recognized document type, configured fallback, then `UnsupportedDocumentTypeError`. An explicit skill name is validated against the discovered registry. An unsupported type is never silently assigned an unrelated format by default.

Current document-type mappings include `research_paper`, `ieee_style_research_paper_draft`, `ieee_research_paper`, `literature_review`, `technical_report`, and `research_report`. Template mappings include IEEE conference/numeric, literature review, and technical report identifiers. Edit `DEFAULT_SKILL_RESOLVER_CONFIG` or pass a `SkillResolverConfig` when adding document types/templates. Map keys are case-insensitive.

## Discovery and safety

- Discovery reads only the bounded YAML frontmatter. It does not read the Markdown body or optional resources.
- Frontmatter uses PyYAML's safe loader and rejects duplicate keys, malformed YAML, unknown fields, invalid standard metadata, and a name that differs from its directory.
- Duplicate names across configured roots are marked ambiguous and disabled rather than selected by discovery order. Missing roots and invalid skills are reported in `registry.issues`.
- Configured roots are the trust boundary. Skill files must resolve under their skill directory; symlink skill directories, `SKILL.md` links, resource links, traversal paths, and resource paths outside `references/`, `scripts/`, and `assets/` are rejected.
- Defaults cap frontmatter at 64 KiB, each `SKILL.md` at 1 MiB, and loaded resources at 2 MiB. Adjust these constructor limits for the deployment.
- Nothing in a skill is executed, installed, or treated as authority to bypass application policy. Treat skill text and resource contents as untrusted instructions/data; callers must keep them subordinate to system policy and user intent.

## Scope and future integration

This module only discovers, selects, and loads skills. Module 03 does not connect a selected skill to the research graph, paper writer, renderer, API, or frontend. A later module can pass the selected instruction body into an authorized generation component and load a requested reference or template asset on demand. Script execution remains intentionally unsupported.
