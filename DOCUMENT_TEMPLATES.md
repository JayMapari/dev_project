# Document Template Engine (Module 04)

The engine turns an already validated Module 02 `Document` into LaTeX source using application-owned Jinja2 templates. It does not research, rewrite findings, compile LaTeX, make a PDF, or claim publication compliance.

## Architecture and metadata contract

Bundled metadata and `.tex.j2` files live under `document_generation/templates/builtin/`. `TemplateRegistry` discovers metadata with safe YAML parsing, validates the Pydantic model, and compiles each trusted source at startup. `TemplateResolver` deterministically selects by explicit template ID first, then document type and optional skill. No LLM is called.

`TemplateMetadata` exposes the planning agent's expected fields: `template_id`, `compatible_document_types`, `compatible_skill_ids`, `required_sections`, `section_order`, `citation_style`, `page_limit`, and `formatting`. It also declares supported block types, semantic `template_version`, and the application-owned template filename. `planner_metadata()` omits that filename and returns bounded JSON-compatible planning metadata.

## Public interfaces

```python
from document_generation import (
    DocumentTemplateRenderer, TemplateRegistry, TemplateResolver,
    apply_document_plan,
)

registry = TemplateRegistry()
template = TemplateResolver(registry).resolve(document, skill_id=selection.skill.name)
plan = planner.plan(
    document,
    skill_id=selection,
    skill_instructions=instructions,
    template_metadata=template.planner_metadata(),
)
planned = apply_document_plan(document, plan, template, skill_id=selection.skill.name)
source = DocumentTemplateRenderer(registry).render(planned, template).latex
```

`apply_document_plan` validates document/template/skill identity, exact block IDs and source locations, section IDs, citation/reference IDs, figure/table IDs, and appendix IDs. It returns an immutable layout view that points to the original document; it does not copy or edit findings, references, or block content. Rendering honors the plan's outline, block reassignment, and appendix order.

## Supported templates

| ID | Input document type | Skill | Layout |
| --- | --- | --- | --- |
| `general-research-paper` | `research_paper` | `general-research-paper` | Single-column article |
| `ieee-conference` | `ieee_style_research_paper_draft`, `ieee_research_paper` | `ieee-conference-paper` | `IEEEtran` conference class |
| `technical-report` | `technical_report`, `research_report` | `technical-report` | Report class |
| `literature-review` | `literature_review` | `literature-review` | Single-column synthesis article |

The IEEE source uses `\documentclass[conference]{IEEEtran}` and defaults to numeric citations, two columns, 10 pt, and Letter paper. The `IEEEtran` class is documented for IEEE transactions, journals, and conferences ([CTAN IEEEtran](https://ctan.org/pkg/ieeetran)); IEEE says conference templates provide a consistent proceedings format and should follow the target conference's instructions ([IEEE conference author guidance](https://conferences.ieeeauthorcenter.ieee.org/write-your-paper/authoring-tools-and-templates/)). This is source generation only: no TeX compilation, venue-specific validation, or publication-compliance claim is made.

## Content, formatting, and security

Paragraphs, lists, tables, figures with an application-provided local asset path, equations from a restricted math-character subset, and code are rendered by reusable content dispatchers. Extension blocks or any unsupported type raise explicit errors. Figure URLs are never fetched; figure assets must be passed as safe relative paths in `asset_paths`. Equations containing LaTeX commands are rejected.

All document text and bibliography data are escaped as plain text. Jinja uses `SandboxedEnvironment` and `StrictUndefined`; template sources are fixed application files, and include/import/extends constructs are rejected. There is no user-controlled template path, user LaTeX execution, arbitrary asset loading, or automatic external access. Template YAML and source changes require a trusted application deployment.

Formatting resolution starts with template defaults, applies explicitly supplied `Document.formatting` fields, then optional validated `FormattingOverrides`. The renderer applies paper size, orientation, margins, font size/family, line spacing, citation style, and page-number settings. Current generic layouts require one column; IEEE requires two columns, Letter paper, portrait orientation, 10 pt, and numeric citations. Unsupported custom fonts, headers/footers, or page-number placement fail explicitly. Page budgets remain estimates and are not enforced as compiled page counts.

## Example output

```latex
\documentclass[10pt,a4paper]{article}
\usepackage[a4paper,portrait,top=54pt,right=54pt,bottom=54pt,left=54pt]{geometry}
...
\section{Introduction}
Source-supported text with escaped \% and \_ characters.
...
\begin{thebibliography}{99}
\bibitem{ref1} A. Author. “Existing source title”. 2024.
\end{thebibliography}
\end{document}
```

## Module 06 compilation handoff

`RenderedDocument` carries the generated `latex`, document and template IDs/version, retained `reference_ids`, and a signed asset manifest. Module 06 accepts this immutable result, validates its process-local integrity signature, then compiles it in an isolated temporary workspace. It does not change research data or execute user-authored LaTeX.
