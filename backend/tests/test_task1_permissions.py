import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.seed import DEFAULT_PASSWORD, reset_and_seed

client = TestClient(app)


@pytest.fixture(autouse=True)
def fresh_db():
    reset_and_seed()


def _login(email: str) -> dict[str, str]:
    res = client.post("/api/auth/login", json={"email": email, "password": DEFAULT_PASSWORD})
    assert res.status_code == 200, res.text
    token = res.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _upload_sample_pdf(headers: dict[str, str], case_id: str, title: str, text: str) -> str:
    pdf_bytes = f"%PDF-1.4\n1 0 obj <<>> endobj\n% {text}\n".encode("utf-8")
    res = client.post(
        f"/api/cases/{case_id}/documents/upload",
        headers=headers,
        data={"title": title},
        files={"file": (f"{title}.pdf", pdf_bytes, "application/pdf")},
    )
    assert res.status_code == 200, res.text
    return res.json()["document_id"]


def test_firm_and_case_isolation_across_read_preview_and_search():
    maya = _login("maya@mehtarao.example")
    arjun = _login("arjun@mehtarao.example")
    nisha = _login("nisha@mehtarao.example")
    kabir = _login("kabir@reviewer.example")
    leena = _login("leena@iyermenon.example")

    maya_cases = {c["title"]: c["id"] for c in client.get("/api/cases", headers=maya).json()["cases"]}
    leena_cases = {c["title"]: c["id"] for c in client.get("/api/cases", headers=leena).json()["cases"]}

    sahyadri_id = maya_cases["Purchase of Kaveri Devices"]
    aravali_id = maya_cases["Aravali Research Restricted Dispute"]
    malabar_id = leena_cases["Malabar Trading Supplier Dispute"]

    sahyadri_doc = _upload_sample_pdf(maya, sahyadri_id, "Sahyadri Draft", "Acquisition terms")
    aravali_doc = _upload_sample_pdf(maya, aravali_id, "Aravali Brief", "Restricted brief")
    malabar_doc = _upload_sample_pdf(leena, malabar_id, "Malabar Agreement", "Supplier dispute")

    # Allowed reads
    assert client.get(f"/api/documents/{aravali_doc}/preview", headers=maya).status_code == 200
    assert client.get(f"/api/documents/{malabar_doc}/preview", headers=leena).status_code == 200

    # Blocked reads: Nisha cannot open Aravali
    for endpoint in [
        f"/api/cases/{aravali_id}",
        f"/api/cases/{aravali_id}/search?q=Restricted",
        f"/api/documents/{aravali_doc}/preview",
        f"/api/documents/{aravali_doc}/download",
    ]:
        res = client.get(endpoint, headers=nisha)
        assert res.status_code == 403
        assert "Aravali" not in res.text

    # Blocked reads: Mehta & Rao team cannot open Malabar
    for actor in [maya, arjun, nisha, kabir]:
        assert client.get(f"/api/documents/{malabar_doc}/preview", headers=actor).status_code == 403
        assert client.get(f"/api/cases/{malabar_id}/search?q=Supplier", headers=actor).status_code == 403

    # Blocked reads: Leena cannot open any Sahyadri document
    assert client.get(f"/api/documents/{sahyadri_doc}/preview", headers=leena).status_code == 403
    assert client.get(f"/api/cases/{sahyadri_id}/search?q=Acquisition", headers=leena).status_code == 403


def test_invitation_single_use_and_member_removal_blocks_old_token():
    maya = _login("maya@mehtarao.example")
    nisha = _login("nisha@mehtarao.example")

    sahyadri_id = next(
        c["id"] for c in client.get("/api/cases", headers=maya).json()["cases"]
        if c["title"] == "Purchase of Kaveri Devices"
    )

    # Create invitation & accept once
    inv = client.post(
        f"/api/cases/{sahyadri_id}/invitations",
        headers=maya,
        json={"email": "outside@counsel.legal", "role": "reviewer", "expires_hours": 24},
    )
    assert inv.status_code == 200
    raw_token = inv.json()["invite_token"]

    accept1 = client.post(
        f"/api/auth/invitations/{raw_token}/accept",
        json={"full_name": "Outside Counsel", "password": "Password123!"},
    )
    assert accept1.status_code == 200
    # Second use must fail
    accept2 = client.post(
        f"/api/auth/invitations/{raw_token}/accept",
        json={"full_name": "Outside Counsel", "password": "Password123!"},
    )
    assert accept2.status_code == 400

    # Remove Nisha's access -> her existing JWT must immediately fail
    nisha_id = client.get("/api/auth/me", headers=nisha).json()["id"]
    rem = client.patch(
        f"/api/cases/{sahyadri_id}/members/{nisha_id}",
        headers=maya,
        json={"remove": True},
    )
    assert rem.status_code == 200

    assert client.get(f"/api/cases/{sahyadri_id}", headers=nisha).status_code == 403
