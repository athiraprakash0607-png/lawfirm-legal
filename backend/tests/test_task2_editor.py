import io
import pytest
from docx import Document as DocxDocument
from fastapi.testclient import TestClient

from app.main import app
from app.seed import DEFAULT_PASSWORD, reset_and_seed

client = TestClient(app)


@pytest.fixture(autouse=True)
def fresh_db():
    reset_and_seed()


def _login(email: str) -> dict[str, str]:
    res = client.post("/api/auth/login", json={"email": email, "password": DEFAULT_PASSWORD})
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _make_bilingual_docx() -> bytes:
    d = DocxDocument()
    d.add_heading("Client Note / ग्राहक निर्देश", level=1)
    p = d.add_paragraph()
    r1 = p.add_run("Important: ")
    r1.bold = True
    r2 = p.add_run("कृपया समय पर समझौता जांचें। ")
    r2.italic = True
    d.add_paragraph("First bullet item", style="List Bullet")
    d.add_paragraph("Second numbered item / दूसरा बिंदु", style="List Number")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def test_docx_roundtrip_preserves_formatting_and_hindi():
    arjun = _login("arjun@mehtarao.example")
    sahyadri_id = next(
        c["id"] for c in client.get("/api/cases", headers=arjun).json()["cases"]
        if c["title"] == "Purchase of Kaveri Devices"
    )

    up = client.post(
        f"/api/cases/{sahyadri_id}/documents/upload",
        headers=arjun,
        data={"title": "Bilingual Note"},
        files={
            "file": (
                "03_bilingual_client_note.docx",
                _make_bilingual_docx(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert up.status_code == 200
    doc_id = up.json()["document_id"]

    ed = client.get(f"/api/documents/{doc_id}/editor", headers=arjun)
    assert ed.status_code == 200
    branch_id = ed.json()["active_branch_id"]
    content = ed.json()["head_revision"]["content_json"]

    # Export DOCX and verify Hindi, heading, lists, bold, italic survive
    exp = client.get(f"/api/documents/{doc_id}/export-docx?branch_id={branch_id}", headers=arjun)
    assert exp.status_code == 200
    reopened = DocxDocument(io.BytesIO(exp.content))
    all_text = "\n".join(p.text for p in reopened.paragraphs)
    assert "ग्राहक निर्देश" in all_text
    assert "कृपया समय पर समझौता जांचें।" in all_text
    assert "First bullet item" in all_text
    assert "दूसरा बिंदु" in all_text
    assert any(r.bold for p in reopened.paragraphs for r in p.runs)
    assert any(r.italic for p in reopened.paragraphs for r in p.runs)


def test_comments_move_delete_and_review_table_source_pinning():
    arjun = _login("arjun@mehtarao.example")
    kabir = _login("kabir@reviewer.example")
    sahyadri_id = next(
        c["id"] for c in client.get("/api/cases", headers=arjun).json()["cases"]
        if c["title"] == "Purchase of Kaveri Devices"
    )

    # Upload agreement v1 and commercial terms with conflicting values & no notice period
    d1 = DocxDocument()
    d1.add_paragraph("Clause 1: The Effective date shall be 15 June 2027.")
    d1.add_paragraph("Clause 2: The maximum liability cap shall be INR 3,000,000.")
    b1 = io.BytesIO()
    d1.save(b1)

    up1 = client.post(
        f"/api/cases/{sahyadri_id}/documents/upload",
        headers=arjun,
        data={"title": "Sahyadri Agreement v1"},
        files={"file": ("01_v1.docx", b1.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    doc_id = up1.json()["document_id"]

    d2 = DocxDocument()
    d2.add_paragraph("Proposed effective date: 1 July 2027.")
    d2.add_paragraph("Proposed liability cap: INR 5,000,000.")
    d2.add_paragraph("No notice period has been agreed.")
    b2 = io.BytesIO()
    d2.save(b2)
    client.post(
        f"/api/cases/{sahyadri_id}/documents/upload",
        headers=arjun,
        data={"title": "Commercial Terms"},
        files={"file": ("02_terms.docx", b2.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )

    rt = client.get(f"/api/cases/{sahyadri_id}/review-table?refresh=true", headers=arjun).json()["rows"]
    by_key = {r["field_key"]: r for r in rt}
    assert "Different values" in by_key["effective_date"]["review_status"]
    assert "Different values" in by_key["liability_cap"]["review_status"]
    assert "Unknown" in by_key["notice_period"]["review_status"]
    assert "0 days" not in by_key["notice_period"]["review_status"]

    # Lawyer correction is NOT partner approval
    corr = client.post(
        f"/api/cases/{sahyadri_id}/review-table/liability_cap/correction",
        headers=arjun,
        json={"value": "INR 4,000,000", "note": "Client compromise"},
    )
    assert corr.status_code == 200
    assert corr.json()["is_approved"] is False

    # Upload v2 on the same document -> old citation must be labeled older_version
    d1_v2 = DocxDocument()
    d1_v2.add_paragraph("Clause 1: The Effective date shall be 20 June 2027.")
    b1_v2 = io.BytesIO()
    d1_v2.save(b1_v2)
    client.post(
        f"/api/cases/{sahyadri_id}/documents/upload",
        headers=arjun,
        data={"document_id": doc_id},
        files={"file": ("07_v2.docx", b1_v2.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    cit_id = by_key["effective_date"]["entries"][0]["citation_id"]
    cit_res = client.get(f"/api/citations/{cit_id}", headers=arjun).json()
    assert cit_res["source_status"] == "older_version"

    # Kabir comments on clause 1 -> delete clause 1 -> comment becomes unresolved
    ed = client.get(f"/api/documents/{doc_id}/editor", headers=kabir).json()
    branch_id = ed["active_branch_id"]
    content = ed["head_revision"]["content_json"]
    block_id = content["content"][0]["attrs"]["block_id"]

    c_res = client.post(
        f"/api/documents/{doc_id}/comments",
        headers=kabir,
        json={"branch_id": branch_id, "body": "Verify this date", "anchor_block_id": block_id, "anchor_quote": "15 June 2027"},
    )
    assert c_res.status_code == 200

    # Delete the commented paragraph
    content["content"] = [{"type": "paragraph", "content": [{"type": "text", "text": "Unrelated clause"}]}]
    client.post(
        f"/api/documents/{doc_id}/branches/{branch_id}/revisions",
        headers=arjun,
        json={"content_json": content, "change_note": "Removed clause 1"},
    )
    ed_after = client.get(f"/api/documents/{doc_id}/editor?branch_id={branch_id}", headers=kabir).json()
    assert ed_after["comments"][0]["anchor_status"] == "unresolved"
