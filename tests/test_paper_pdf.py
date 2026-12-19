"""PDF export layout and content regression checks."""
from io import BytesIO

from pypdf import PdfReader
from fastapi.testclient import TestClient

from api.paper_pdf import render_paper_pdf
from api.auth import require_user
from api.main import create_app
from database import db


def test_rendered_paper_is_letter_sized_two_column_pdf_with_academic_sections():
    paper = {
        "title": "Ancient Indian Astronomy and Calendar Systems",
        "abstract": "This paper reviews documented calendar systems and astronomy [1].",
        "keywords": ["Indian astronomy", "calendar systems"],
        "paper_details": {
            "author_name": "Example Student", "department": "Computer Engineering",
            "institution": "Example College", "academic_year": "2026–27",
            "acknowledgment": "The author thanks the faculty advisers.",
        },
        "sections": [
            {"title": "I. Introduction", "content": "The historical record describes multiple systems [1]."},
            {"title": "Background", "content": "| System | Period |\n|---|---|\n| Solar | Annual |\n| Lunar | Monthly |"},
            {"title": "Scope", "content": "The paper compares documented traditions."},
            {"title": "Methodology", "content": "This secondary-source synthesis reviews cited material."},
            {"title": "Findings", "content": "Findings are reported with their historical context [1]."},
            {"title": "Discussion", "content": "Evidence availability differs across periods."},
            {"title": "Conclusion", "content": "The cited sources support a qualified summary."},
        ],
        "references": [{"author": "A. Researcher", "title": "Calendar Systems", "publisher": "Journal Example",
                        "published_date": "2024", "url": "https://example.org/calendar"}],
    }
    rendered = render_paper_pdf(paper)
    reader = PdfReader(BytesIO(rendered))
    assert rendered.startswith(b"%PDF-")
    assert len(reader.pages) >= 1
    assert float(reader.pages[0].mediabox.width) == 612
    assert float(reader.pages[0].mediabox.height) == 792
    font_names = [str(font.get_object().get("/BaseFont", ""))
                  for font in reader.pages[0].get("/Resources", {}).get("/Font", {}).values()]
    assert any("TimesNewRomanPS" in name or "LiberationSerif" in name for name in font_names)
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    for expected in (paper["title"], "Example Student", "Abstract", "Index Terms",
                     "I. INTRODUCTION", "VII. CONCLUSION", "REFERENCES", "Calendar Systems",
                     "The author thanks the faculty advisers"):
        assert expected in text
    assert "Solar" in text and "Lunar" in text


def test_pdf_download_endpoint_is_authenticated_private_and_ownership_scoped(monkeypatch):
    paper = {
        "title": "A Sample College Paper",
        "abstract": "A source-based summary [1].",
        "keywords": ["research"],
        "sections": [{"title": "I. Introduction", "content": "A supported introduction."}],
        "references": [{"title": "Source", "url": "https://example.org/source"}],
        "paper_details": {"author_name": "Student"},
    }
    session = {"status": "completed", "payload": {"output_format": "ieee_paper", "final_paper": paper}}
    monkeypatch.setattr(db, "get_session", lambda research_id, user_id: session if user_id == "owner" else None)
    app = create_app()
    app.dependency_overrides[require_user] = lambda: {"user_id": "owner"}
    client = TestClient(app)

    response = client.get("/research/paper-run/paper.pdf")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == 'attachment; filename="A-Sample-College-Paper.pdf"'
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-paper-review-status"] == "complete"
    assert response.content.startswith(b"%PDF-")
    assert "A Sample College Paper" in "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(response.content)).pages)

    monkeypatch.setattr(db, "get_session", lambda research_id, user_id: None)
    other_client = TestClient(app)
    assert other_client.get("/research/paper-run/paper.pdf").status_code == 404

    session["status"] = "failed"
    session["payload"].update({
        "research_findings": [{"url": "https://example.org/source", "content": "Source evidence."}],
        "verified_claims": [],
        "agent_status": {"fact_checker": "completed", "reviewer": "failed"},
    })
    monkeypatch.setattr(db, "get_session", lambda research_id, user_id: session if user_id == "owner" else None)
    saved = client.get("/research/paper-run/paper")
    assert saved.status_code == 200 and saved.json() == paper
    pending_pdf = client.get("/research/paper-run/paper.pdf")
    assert pending_pdf.status_code == 200
    assert pending_pdf.headers["x-paper-review-status"] == "pending"
    assert "Reviewer check pending" in "\n".join(
        page.extract_text() or "" for page in PdfReader(BytesIO(pending_pdf.content)).pages
    )


def test_long_paper_flows_across_columns_and_pages_without_losing_references():
    paragraph = "The reviewed evidence describes qualified findings in specific research contexts [1]. "
    paper = {
        "title": "A Multi-Page Research Review", "abstract": "A concise summary of the evidence.",
        "keywords": ["evidence", "research", "review"], "paper_details": {},
        "sections": [{
            "title": title,
            "content": "\n\n".join(paragraph * 30 for _ in range(3)),
        } for title in ("Introduction", "Related Work", "Methodology", "Findings", "Discussion", "Conclusion")],
        "references": [{"title": "Supporting Source", "url": "https://example.org/source"}],
    }
    reader = PdfReader(BytesIO(render_paper_pdf(paper)))

    assert len(reader.pages) >= 2
    assert all(float(page.mediabox.width) == 612 and float(page.mediabox.height) == 792 for page in reader.pages)
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "IV. FINDINGS" in text and "VI. CONCLUSION" in text
    assert "REFERENCES" in text and "https://example.org/source" in text

