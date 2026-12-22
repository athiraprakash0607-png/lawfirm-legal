"""Repeatable seed & reset command: `python -m app.seed --reset`."""

import argparse
import json
import shutil
from pathlib import Path

from app.config import settings
from app.core.auth import hash_password
from app.core.encryption import encrypt_and_store_file, validate_upload_file
from app.db import Base, SessionLocal, engine
from app.models.workspace import (
    Case,
    CaseMembership,
    Client,
    Document,
    Firm,
    FirmMembership,
    StoredFile,
    User,
)

DEFAULT_PASSWORD = "Password123!"

TEST_USERS = [
    ("maya@mehtarao.example", "Maya Sen", "Mehta & Rao Legal", False),
    ("arjun@mehtarao.example", "Arjun Rao", "Mehta & Rao Legal", False),
    ("nisha@mehtarao.example", "Nisha Verma", "Mehta & Rao Legal", False),
    ("kabir@reviewer.example", "Kabir Das", "Mehta & Rao Legal", True),
    ("leena@iyermenon.example", "Leena Shah", "Iyer & Menon Associates", False),
]


def reset_and_seed() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)

    storage_dir = Path(settings.upload_storage_dir)
    if storage_dir.exists():
        shutil.rmtree(storage_dir)
    storage_dir.mkdir(parents=True, exist_ok=True)

    db = SessionLocal()
    try:
        firm_mr = Firm(name="Mehta & Rao Legal")
        firm_im = Firm(name="Iyer & Menon Associates")
        db.add_all([firm_mr, firm_im])
        db.flush()

        firms_by_name = {firm_mr.name: firm_mr, firm_im.name: firm_im}

        client_sahyadri = Client(firm_id=firm_mr.id, name="Sahyadri Components")
        client_aravali = Client(firm_id=firm_mr.id, name="Aravali Research")
        client_malabar = Client(firm_id=firm_im.id, name="Malabar Trading")
        db.add_all([client_sahyadri, client_aravali, client_malabar])
        db.flush()

        case_sahyadri = Case(
            firm_id=firm_mr.id,
            client_id=client_sahyadri.id,
            title="Purchase of Kaveri Devices",
            description="Sahyadri Components acquisition of Kaveri Devices.",
            is_restricted=False,
        )
        case_aravali = Case(
            firm_id=firm_mr.id,
            client_id=client_aravali.id,
            title="Aravali Research Restricted Dispute",
            description="Confidential dispute matter.",
            is_restricted=True,
        )
        case_malabar = Case(
            firm_id=firm_im.id,
            client_id=client_malabar.id,
            title="Malabar Trading Supplier Dispute",
            description="Supplier dispute for Malabar Trading.",
            is_restricted=True,
        )
        db.add_all([case_sahyadri, case_aravali, case_malabar])
        db.flush()

        users_by_email: dict[str, User] = {}
        for email, full_name, firm_name, is_ext in TEST_USERS:
            u = User(email=email, full_name=full_name, password_hash=hash_password(DEFAULT_PASSWORD))
            db.add(u)
            db.flush()
            users_by_email[email] = u
            db.add(FirmMembership(firm_id=firms_by_name[firm_name].id, user_id=u.id, is_external_invite=is_ext))

        # Case memberships matching seed_data.json
        memberships = [
            (case_sahyadri.id, "maya@mehtarao.example", "partner"),
            (case_sahyadri.id, "arjun@mehtarao.example", "editor"),
            (case_sahyadri.id, "nisha@mehtarao.example", "editor"),
            (case_sahyadri.id, "kabir@reviewer.example", "reviewer"),
            (case_aravali.id, "maya@mehtarao.example", "partner"),
            (case_aravali.id, "arjun@mehtarao.example", "editor"),
            (case_malabar.id, "leena@iyermenon.example", "partner"),
        ]
        for cid, email, role in memberships:
            db.add(CaseMembership(case_id=cid, user_id=users_by_email[email].id, role=role))

        # Import sample_data/sources/ if present
        sources_dir = Path(settings.sample_data_dir) / "sources"
        if sources_dir.exists():
            file_case_map = [
                ("01_acquisition_agreement_v1.docx", case_sahyadri.id, "Sahyadri agreement — first draft", "editable"),
                ("02_commercial_terms.pdf", case_sahyadri.id, "Sahyadri commercial terms", "source_pdf"),
                ("03_bilingual_client_note.docx", case_sahyadri.id, "Sahyadri English/Hindi client note", "source_docx"),
                ("04_due_diligence_note.pdf", case_sahyadri.id, "Sahyadri document review note", "source_pdf"),
                ("05_requested_amendments.docx", case_sahyadri.id, "Sahyadri requested amendments", "source_docx"),
                ("06_closing_checklist.pdf", case_sahyadri.id, "Sahyadri closing checklist", "source_pdf"),
                ("08_aravali_restricted_dispute.pdf", case_aravali.id, "Aravali restricted dispute brief", "source_pdf"),
                ("09_malabar_supplier_agreement.docx", case_malabar.id, "Malabar supplier agreement", "source_docx"),
            ]
            maya_id = users_by_email["maya@mehtarao.example"].id
            leena_id = users_by_email["leena@iyermenon.example"].id
            for fname, cid, title, kind in file_case_map:
                fpath = sources_dir / fname
                if fpath.exists():
                    raw = fpath.read_bytes()
                    mime_type, _ = validate_upload_file(fname, raw)
                    enc_path, sha = encrypt_and_store_file(raw)
                    uploader = leena_id if cid == case_malabar.id else maya_id
                    doc = Document(case_id=cid, title=title, doc_kind=kind, created_by=uploader)
                    db.add(doc)
                    db.flush()
                    db.add(
                        StoredFile(
                            document_id=doc.id,
                            version_num=1,
                            original_filename=fname,
                            mime_type=mime_type,
                            size_bytes=len(raw),
                            sha256_hash=sha,
                            encrypted_path=enc_path,
                            uploaded_by=uploader,
                        )
                    )
            print(f"Imported sample files from {sources_dir.resolve()}")
        else:
            print(f"Note: {sources_dir} not found yet; seeded firms, cases, and users only.")

        db.commit()
        print("Seed complete. Local test password for all accounts:", DEFAULT_PASSWORD)
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true", help="Drop and re-seed database")
    args = parser.parse_args()
    reset_and_seed()
