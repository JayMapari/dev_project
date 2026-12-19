"""Server-side PDF rendering for college research-paper drafts.

The layout follows the supplied IEEE-like example: US Letter, a centered title
and byline, then justified two-column body text with compact numbered references.
"""
from __future__ import annotations

import html
import re
from datetime import datetime
from email.utils import parsedate_to_datetime
from io import BytesIO
from pathlib import Path
from typing import Any, Iterable

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate, Frame, FrameBreak, KeepTogether, PageTemplate, Paragraph,
    Spacer, Table, TableStyle,
)


def _register_fonts() -> tuple[str, str, str, str]:
    """Prefer installed Times New Roman; use metrically compatible Liberation Serif in Linux."""
    candidates = (
        (Path("/app/paper-fonts"), "times.ttf", "timesbd.ttf", "timesi.ttf", "timesbi.ttf"),
        (Path("C:/Windows/Fonts"), "times.ttf", "timesbd.ttf", "timesi.ttf", "timesbi.ttf"),
    )
    # PAPER_FONT_DIR lets deployments mount properly licensed fonts privately.
    import os
    configured = os.getenv("PAPER_FONT_DIR")
    if configured:
        candidates = ((Path(configured), "times.ttf", "timesbd.ttf", "timesi.ttf", "timesbi.ttf"),) + candidates
    for directory, regular, bold, italic, bold_italic in candidates:
        paths = [directory / name for name in (regular, bold, italic, bold_italic)]
        if all(path.is_file() for path in paths):
            try:
                for name, path in zip(("PaperTimes", "PaperTimes-Bold", "PaperTimes-Italic", "PaperTimes-BoldItalic"), paths):
                    if name not in pdfmetrics.getRegisteredFontNames():
                        pdfmetrics.registerFont(TTFont(name, str(path)))
                pdfmetrics.registerFontFamily(
                    "PaperTimes", normal="PaperTimes", bold="PaperTimes-Bold",
                    italic="PaperTimes-Italic", boldItalic="PaperTimes-BoldItalic",
                )
                return ("PaperTimes", "PaperTimes-Bold", "PaperTimes-Italic", "PaperTimes-BoldItalic")
            except (OSError, ValueError):
                continue

    # Debian's fonts-liberation package ships an open Times New Roman metric-compatible face.
    liberation = Path("/usr/share/fonts/truetype/liberation")
    aliases = ("LiberationSerif", "LiberationSerif-Bold", "LiberationSerif-Italic", "LiberationSerif-BoldItalic")
    files = ("LiberationSerif-Regular.ttf", "LiberationSerif-Bold.ttf",
             "LiberationSerif-Italic.ttf", "LiberationSerif-BoldItalic.ttf")
    if all((liberation / name).is_file() for name in files):
        for alias, filename in zip(aliases, files):
            if alias not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont(alias, str(liberation / filename)))
        pdfmetrics.registerFontFamily(aliases[0], normal=aliases[0], bold=aliases[1], italic=aliases[2], boldItalic=aliases[3])
        return aliases
    # ReportLab's built-in Times is the final portable fallback (not embedded).
    return ("Times-Roman", "Times-Bold", "Times-Italic", "Times-BoldItalic")


_FONT, _FONT_BOLD, _FONT_ITALIC, _FONT_BOLD_ITALIC = _register_fonts()


def _escape_inline(value: str) -> str:
    """Escape untrusted model output before enabling a tiny safe Markdown subset."""
    value = html.escape(value, quote=False)
    value = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", value)
    value = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<i>\1</i>", value)
    value = re.sub(r"`([^`]+)`", r"<font name='Courier'>\1</font>", value)
    value = re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+)\)", r"\1 (\2)", value)
    return value


def _style(font: str, size: float, leading: float, **kwargs: Any) -> ParagraphStyle:
    return ParagraphStyle(
        f"paper-{font}-{size}-{len(kwargs)}", fontName=font, fontSize=size,
        leading=leading, textColor=colors.black, allowWidows=0, allowOrphans=0,
        **kwargs,
    )


def _paragraph(text: str, style: ParagraphStyle) -> Paragraph:
    # Preserve line breaks, but never allow source content to inject arbitrary PDF markup.
    return Paragraph(_escape_inline(text.strip()).replace("\n", "<br/>").replace("  ", " &#160;"), style)


def _split_table_row(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _is_separator(line: str) -> bool:
    cells = _split_table_row(line)
    return bool(cells) and all(re.fullmatch(r":?-{3,}:?", cell.replace(" ", "")) for cell in cells)


def _table(rows: list[list[str]], width: float, styles: dict[str, ParagraphStyle]) -> Table:
    column_count = max(map(len, rows))
    normalized = [row + [""] * (column_count - len(row)) for row in rows]
    cell_style = styles["table"]
    cells = [[_paragraph(cell, styles["table_header"] if row_no == 0 else cell_style)
              for cell in row] for row_no, row in enumerate(normalized)]
    table = Table(cells, colWidths=[width / column_count] * column_count, repeatRows=1,
                  hAlign="LEFT", splitByRow=1)
    table.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), _FONT),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eeeeee")),
        ("LINEBELOW", (0, 0), (-1, 0), 0.55, colors.black),
        ("LINEBELOW", (0, 1), (-1, -1), 0.25, colors.HexColor("#777777")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]))
    return table


def _markdown_flowables(text: str, width: float, styles: dict[str, ParagraphStyle]) -> list[Any]:
    result: list[Any] = []
    paragraph_lines: list[str] = []
    lines = text.splitlines()

    def flush() -> None:
        if paragraph_lines:
            result.append(_paragraph(" ".join(part.strip() for part in paragraph_lines), styles["body"]))
            result.append(Spacer(1, 2.0))
            paragraph_lines.clear()

    index = 0
    while index < len(lines):
        line = lines[index].strip()
        if not line:
            flush()
            index += 1
            continue
        if line.startswith("|") and index + 1 < len(lines) and lines[index + 1].strip().startswith("|"):
            flush()
            table_lines = [line]
            index += 1
            while index < len(lines) and lines[index].strip().startswith("|"):
                table_lines.append(lines[index].strip())
                index += 1
            rows = [_split_table_row(row) for row in table_lines if not _is_separator(row)]
            if rows:
                result.append(_table(rows, width, styles))
                result.append(Spacer(1, 4))
            continue
        heading = re.match(r"^(#{1,3})\s+(.+)$", line)
        if heading:
            flush()
            result.append(_paragraph(heading.group(2), styles["subheading"]))
            index += 1
            continue
        item = re.match(r"^\s*[-*+]\s+(.+)$", line)
        numbered = re.match(r"^\s*\d+[.)]\s+(.+)$", line)
        if item or numbered:
            flush()
            bullet = "•" if item else ""
            result.append(_paragraph(f"{bullet} {item.group(1) if item else numbered.group(1)}", styles["list"]))
            index += 1
            continue
        paragraph_lines.append(line)
        index += 1
    flush()
    return result


def _roman(number: int) -> str:
    pairs = ((10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I"))
    output = ""
    for value, numeral in pairs:
        while number >= value:
            output += numeral
            number -= value
    return output


def _section_title(value: str, index: int) -> str:
    title = re.sub(r"^(?:(?:[IVXLCDM]+|\d+)[.)]?\s+)+", "", str(value).strip(), flags=re.I)
    if title.casefold() in {"acknowledgment", "acknowledgement", "references"}:
        return title.upper()
    return f"{_roman(index)}. {title.upper()}"


def _reference_text(reference: dict[str, Any], number: int) -> str:
    pieces: list[str] = []
    author = reference.get("author")
    title = reference.get("title")
    publisher = reference.get("publisher")
    published = reference.get("published_date")
    if isinstance(author, str) and author.strip():
        pieces.append(author.strip().rstrip(".,"))
    if isinstance(title, str) and title.strip():
        pieces.append(f'“{title.strip().rstrip(".,")}”')
    if isinstance(publisher, str) and publisher.strip():
        pieces.append(publisher.strip().rstrip(".,"))
    if isinstance(published, str) and published.strip():
        pieces.append(_reference_year(published) or published.strip())
    citation = ", ".join(pieces)
    url = reference.get("url")
    if isinstance(url, str) and url.strip():
        citation += (". " if citation else "") + f"Available: {url.strip()}"
    return f"[{number}] " + citation.rstrip(". ") + "."


def _reference_year(value: str) -> str | None:
    """Reduce machine-style publication dates to the year, excluding crawl times."""
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(value.strip())
        except (TypeError, ValueError, OverflowError):
            return value.strip() if re.fullmatch(r"(?:19|20)\d{2}", value.strip()) else None
    return str(parsed.year)


def render_paper_pdf(paper: dict[str, Any], *, review_pending: bool = False) -> bytes:
    """Render a paper draft as a self-contained, real PDF document."""
    title = str(paper.get("title") or "Research Paper")[:240]
    details = paper.get("paper_details") if isinstance(paper.get("paper_details"), dict) else {}
    sections = paper.get("sections") if isinstance(paper.get("sections"), list) else []
    references = paper.get("references") if isinstance(paper.get("references"), list) else []

    page_width, page_height = letter
    margin = 0.68 * inch
    gutter = 0.23 * inch
    column_width = (page_width - 2 * margin - gutter) / 2
    # Reserve one full-width title/byline block before the two-column body.
    # The previous 1.25in frame was too short for long titles and affiliations;
    # ReportLab overflowed the author into the first column and moved the
    # abstract into the second column after FrameBreak.
    body_top = page_height - margin - 2.0 * inch
    body_height = body_top - margin
    header_height = 1.9 * inch
    first_left = Frame(margin, margin, column_width, body_height, id="first-left", leftPadding=0,
                       rightPadding=0, topPadding=0, bottomPadding=0)
    first_right = Frame(margin + column_width + gutter, margin, column_width, body_height,
                        id="first-right", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    title_frame = Frame(margin, body_top + 0.05 * inch, page_width - 2 * margin, header_height,
                        id="title", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    later_left = Frame(margin, margin, column_width, page_height - 2 * margin,
                       id="later-left", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    later_right = Frame(margin + column_width + gutter, margin, column_width, page_height - 2 * margin,
                        id="later-right", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    styles = {
        "title": _style(_FONT_BOLD, 22, 25, alignment=TA_CENTER, spaceAfter=7),
        "byline": _style(_FONT, 10, 12, alignment=TA_CENTER),
        "meta": _style(_FONT_ITALIC, 9, 10.5, alignment=TA_CENTER),
        "abstract_label": _style(_FONT_BOLD, 9, 10, alignment=TA_LEFT, spaceAfter=2),
        "body": _style(_FONT, 10, 11.5, alignment=TA_JUSTIFY, firstLineIndent=0,
                        splitLongWords=1, spaceAfter=1),
        "section": _style(_FONT_BOLD, 10, 11.5, alignment=TA_CENTER, spaceBefore=4, spaceAfter=3,
                          keepWithNext=True),
        "subheading": _style(_FONT_ITALIC, 9, 10.5, alignment=TA_LEFT, spaceBefore=2, spaceAfter=1,
                             keepWithNext=True),
        "keywords": _style(_FONT, 9, 10.5, alignment=TA_LEFT, spaceBefore=2, spaceAfter=5),
        "list": _style(_FONT, 10, 11.5, alignment=TA_LEFT, leftIndent=8, firstLineIndent=-7),
        "table": _style(_FONT, 8, 9, alignment=TA_LEFT),
        "table_header": _style(_FONT_BOLD, 8, 9, alignment=TA_LEFT),
        "reference": _style(_FONT, 8, 9.2, alignment=TA_LEFT, leftIndent=14, firstLineIndent=-14,
                             spaceAfter=2, splitLongWords=1),
    }

    class PaperDoc(BaseDocTemplate):
        def __init__(self, target: BytesIO) -> None:
            super().__init__(target, pagesize=letter, leftMargin=margin, rightMargin=margin,
                             topMargin=margin, bottomMargin=margin, title=title,
                             author=str(details.get("author_name") or ""))
            self.addPageTemplates([
                PageTemplate(id="First", frames=[title_frame, first_left, first_right],
                             autoNextPageTemplate="Later"),
                PageTemplate(id="Later", frames=[later_left, later_right]),
            ])

    story: list[Any] = [Paragraph(_escape_inline(title), styles["title"])]
    author = str(details.get("author_name") or "")
    affiliation = ", ".join(str(details.get(key) or "").strip()
                            for key in ("department", "institution") if str(details.get(key) or "").strip())
    if author:
        story.append(Paragraph(_escape_inline(author), styles["byline"]))
    if affiliation:
        story.append(Paragraph(_escape_inline(affiliation), styles["meta"]))
    academic_year = str(details.get("academic_year") or "").strip()
    if academic_year:
        story.append(Paragraph(_escape_inline(f"Academic Year: {academic_year}"), styles["meta"]))
    if review_pending:
        story.append(Paragraph("Reviewer check pending", styles["meta"]))
    story.append(FrameBreak())

    abstract = str(paper.get("abstract") or "").strip()
    if abstract:
        story.append(KeepTogether([Paragraph("Abstract—", styles["abstract_label"]),
                                   *_markdown_flowables(abstract, column_width, styles)]))
    keywords = paper.get("keywords") if isinstance(paper.get("keywords"), list) else []
    keyword_text = ", ".join(str(keyword) for keyword in keywords if str(keyword).strip())
    if keyword_text:
        terms = Paragraph(f"<b>Index Terms—</b> {_escape_inline(keyword_text)}", styles["keywords"])
        term_rule = Table([[terms]], colWidths=[column_width], hAlign="LEFT")
        term_rule.setStyle(TableStyle([
            ("LINEABOVE", (0, 0), (-1, 0), 0.6, colors.black),
            ("LINEBELOW", (0, 0), (-1, -1), 0.6, colors.black),
            ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
        ]))
        story.append(term_rule)

    valid_sections = [section for section in sections if isinstance(section, dict)
                      and str(section.get("title") or "").strip()
                      and str(section.get("content") or "").strip()]
    section_index = 0
    for section in valid_sections:
        content = str(section.get("content") or "").strip()
        heading = str(section.get("title") or "").strip()
        section_index += 1
        story.append(Paragraph(_escape_inline(_section_title(heading, section_index)), styles["section"]))
        story.extend(_markdown_flowables(content, column_width, styles))

    acknowledgment = str(details.get("acknowledgment") or "").strip()
    if acknowledgment:
        story.append(Paragraph("ACKNOWLEDGMENT", styles["section"]))
        story.extend(_markdown_flowables(acknowledgment, column_width, styles))
    valid_references = [reference for reference in references if isinstance(reference, dict)]
    if valid_references:
        first_reference = Paragraph(
            _escape_inline(_reference_text(valid_references[0], 1)), styles["reference"],
        )
        story.append(KeepTogether([Paragraph("REFERENCES", styles["section"]), first_reference]))
        for number, reference in enumerate(valid_references[1:], start=2):
            # Keep each bibliography entry intact when it moves between columns
            # or pages, so a page never begins with an unnumbered URL fragment.
            story.append(KeepTogether([
                Paragraph(_escape_inline(_reference_text(reference, number)), styles["reference"]),
            ]))

    target = BytesIO()
    PaperDoc(target).build(story)
    return target.getvalue()
