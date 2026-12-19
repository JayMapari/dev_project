---
name: ieee-conference-paper
description: Guides a research paper explicitly requested in IEEE conference style or using an IEEE conference template, while respecting the target conference's supplied author instructions.
metadata:
  owner: evolve-ai
  version: "1.0"
---

# IEEE Conference Paper

Applicable Module 02 document type: `ieee_style_research_paper_draft` (also selected by configured IEEE conference templates).

Use this skill only when the user requests IEEE conference style or the selected document template identifies it. A conference's official author kit and supplied template take precedence: IEEE venues can specify different page limits, layout details, and submission rules.

## Paper structure

- Use the supplied research question, methods, results, limitations, and sources. Never manufacture experiments, measurements, affiliations, or conclusions.
- Organize the material into a compact scholarly paper: title and author block, abstract, keywords, introduction, relevant background or related work, method or analytical approach when present, results or synthesis, discussion, conclusion, and references as appropriate to the study.
- Number headings only when the chosen template expects numbered headings. Do not insert empty or generic sections merely to imitate a template.
- Preserve the required technical detail while keeping the abstract and introduction focused.

## Citations and presentation

- Use IEEE numeric citations and bibliography ordering only when requested by the document configuration or required by the selected IEEE template.
- Ensure every in-text citation resolves to an included reference, and include no unused or invented sources.
- Preserve supplied equations, tables, figures, units, and captions. Do not change reported values.
- Apply columns, fonts, margins, heading styles, and page limits from the selected official template or author kit. Do not treat a single venue's settings as universal IEEE rules.

## Quality checks

- Check that claims about prior work and the paper's contribution are supported by the source material.
- Ensure methods, results, and conclusions are internally consistent; label limitations and uncertainty.
- Remove unrelated background and unsupported claims of novelty.

## Future document tools

When integrated, use the selected IEEE template renderer for layout, the citation validator for IEEE numeric references, and a document preflight tool for page-limit and missing-field checks. Follow the target venue's author kit where it differs from defaults. This skill does not itself call tools or create files.
