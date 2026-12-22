import hashlib
import secrets
from datetime import datetime, timedelta, timezone

import pymupdf
from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit import log_audit
from app.core.auth import get_current_user
from app.core.encryption import encrypt_and_store_file, read_decrypted_file, validate_upload_file
from app.core.permissions import GENERIC_DENIAL, require_case_access
from app.db import get_db
from app.models.workspace import (
    AuditLog,
    Case,
    CaseMembership,
    Client,
    Document,
    Firm,
    FirmMembership,
    Folder,
    Invitation,
    StoredFile,
    User,
)

router = APIRouter(prefix="/api", tags=["cases"])


def _no_store_headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    headers = {"Cache-Control": "no-store, no-cache, must-revalidate, private", "Pragma": "no-cache"}
    if extra:
        headers.update(extra)
    return headers


def _extract_searchable_text(mime_type: str, data: bytes) -> str:
    if mime_type == "application/pdf":
        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            return "\n".join(page.get_text("text") for page in pdf)
    if mime_type == "text/plain":
        return data.decode("utf-8", errors="replace")
    return ""


class CreateInviteRequest(BaseModel):
    email: str
    role: str = "reviewer"
    expires_hours: int = 24


class UpdateMemberRequest(BaseModel):
    role: str | None = None
    remove: bool = False


class CreateFolderRequest(BaseModel):
    name: str
    parent_folder_id: str | None = None


class UpdateDocumentRequest(BaseModel):
    title: str | None = None
    folder_id: str | None = None
    clear_folder: bool = False


@router.get("/cases")
def list_my_cases(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.execute(
        select(Case, CaseMembership, Firm, Client)
        .join(CaseMembership, CaseMembership.case_id == Case.id)
        .join(FirmMembership, (FirmMembership.firm_id == Case.firm_id) & (FirmMembership.user_id == user.id))
        .join(Firm, Firm.id == Case.firm_id)
        .join(Client, Client.id == Case.client_id)
        .where(CaseMembership.user_id == user.id, CaseMembership.revoked_at.is_(None))
        .order_by(Case.title)
    ).all()

    return {
        "cases": [
            {
                "id": case.id,
                "title": case.title,
                "description": case.description,
                "is_restricted": case.is_restricted,
                "firm_name": firm.name,
                "client_name": client.name,
                "my_role": mem.role,
            }
            for case, mem, firm, client in rows
        ]
    }


@router.get("/cases/{case_id}")
def get_case_overview(case_id: str, response: Response, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    response.headers.update(_no_store_headers())
    case, my_mem = require_case_access(db, user, case_id, "read")
    firm = db.get(Firm, case.firm_id)
    client = db.get(Client, case.client_id)

    folders = db.scalars(select(Folder).where(Folder.case_id == case_id).order_by(Folder.name)).all()
    docs = db.scalars(
        select(Document).where(Document.case_id == case_id, Document.archived_at.is_(None)).order_by(Document.title)
    ).all()

    members_rows = db.execute(
        select(CaseMembership, User)
        .join(User, User.id == CaseMembership.user_id)
        .where(CaseMembership.case_id == case_id, CaseMembership.revoked_at.is_(None))
        .order_by(User.full_name)
    ).all()

    logs = db.scalars(
        select(AuditLog).where(AuditLog.case_id == case_id).order_by(AuditLog.created_at.desc()).limit(25)
    ).all()

    return {
        "case": {
            "id": case.id,
            "title": case.title,
            "description": case.description,
            "is_restricted": case.is_restricted,
            "firm_name": firm.name if firm else "",
            "client_name": client.name if client else "",
            "my_role": my_mem.role,
        },
        "folders": [
            {"id": f.id, "name": f.name, "parent_folder_id": f.parent_folder_id} for f in folders
        ],
        "documents": [
            {
                "id": d.id,
                "title": d.title,
                "doc_kind": d.doc_kind,
                "folder_id": d.folder_id,
                "updated_at": d.updated_at.isoformat(),
                "latest_file_id": d.stored_files[-1].id if d.stored_files else None,
                "latest_version": d.stored_files[-1].version_num if d.stored_files else 0,
            }
            for d in docs
        ],
        "members": [
            {
                "user_id": u.id,
                "full_name": u.full_name,
                "email": u.email,
                "role": m.role,
            }
            for m, u in members_rows
        ],
        "recent_activity": [
            {
                "id": a.id,
                "action": a.action,
                "actor_user_id": a.actor_user_id,
                "resource_type": a.resource_type,
                "resource_id": a.resource_id,
                "metadata_json": a.metadata_json,
                "created_at": a.created_at.isoformat(),
            }
            for a in logs
        ],
    }


@router.post("/cases/{case_id}/invitations")
def create_invitation(
    case_id: str,
    payload: CreateInviteRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_case_access(db, user, case_id, "manage_members")
    if payload.role not in {"partner", "editor", "reviewer"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid role")

    raw_token = secrets.token_urlsafe(24)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    invite = Invitation(
        case_id=case_id,
        email=payload.email.strip().lower(),
        role=payload.role,
        token_hash=token_hash,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=payload.expires_hours),
        created_by=user.id,
    )
    db.add(invite)
    db.flush()
    log_audit(
        db,
        case_id=case_id,
        actor_user_id=user.id,
        action="invitation.created",
        resource_type="invitation",
        resource_id=invite.id,
        metadata={"email": invite.email, "role": invite.role},
    )
    db.commit()
    return {"invitation_id": invite.id, "invite_token": raw_token, "expires_at": invite.expires_at.isoformat()}


@router.patch("/cases/{case_id}/members/{target_user_id}")
def update_case_member(
    case_id: str,
    target_user_id: str,
    payload: UpdateMemberRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_case_access(db, user, case_id, "manage_members")
    membership = db.scalar(
        select(CaseMembership).where(
            CaseMembership.case_id == case_id,
            CaseMembership.user_id == target_user_id,
            CaseMembership.revoked_at.is_(None),
        )
    )
    if not membership:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")

    if payload.remove:
        membership.revoked_at = datetime.now(timezone.utc)
        membership.access_version += 1
        log_audit(
            db,
            case_id=case_id,
            actor_user_id=user.id,
            action="member.removed",
            resource_type="case_membership",
            resource_id=target_user_id,
        )
        db.commit()
        import anyio
        from app.ws.collab import ws_manager
        anyio.from_thread.run(ws_manager.disconnect_user_from_case, case_id, target_user_id)
        return {"status": "removed", "user_id": target_user_id}

    if payload.role:
        if payload.role not in {"partner", "editor", "reviewer"}:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid role")
        membership.role = payload.role
        membership.access_version += 1
        log_audit(
            db,
            case_id=case_id,
            actor_user_id=user.id,
            action="member.role_changed",
            resource_type="case_membership",
            resource_id=target_user_id,
            metadata={"role": payload.role},
        )
        db.commit()
        return {"status": "updated", "user_id": target_user_id, "role": membership.role}

    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No change requested")


@router.post("/cases/{case_id}/folders")
def create_folder(
    case_id: str,
    payload: CreateFolderRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_case_access(db, user, case_id, "manage_folders")
    if payload.parent_folder_id:
        parent = db.get(Folder, payload.parent_folder_id)
        if not parent or parent.case_id != case_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Parent folder not found")

    folder = Folder(case_id=case_id, parent_folder_id=payload.parent_folder_id, name=payload.name.strip())
    db.add(folder)
    db.commit()
    return {"id": folder.id, "name": folder.name, "parent_folder_id": folder.parent_folder_id}


@router.post("/cases/{case_id}/documents/upload")
async def upload_document_file(
    case_id: str,
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    folder_id: str | None = Form(default=None),
    document_id: str | None = Form(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_case_access(db, user, case_id, "upload")
    data = await file.read()
    filename = file.filename or "upload.bin"
    mime_type, ext = validate_upload_file(filename, data)
    encrypted_path, sha256_hex = encrypt_and_store_file(data)

    if document_id:
        doc = db.get(Document, document_id)
        if not doc or doc.case_id != case_id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=GENERIC_DENIAL)
        next_version = max((sf.version_num for sf in doc.stored_files), default=0) + 1
    else:
        doc_kind = "source_pdf" if ext == ".pdf" else "source_docx"
        doc = Document(
            case_id=case_id,
            folder_id=folder_id or None,
            title=(title or filename).strip(),
            doc_kind=doc_kind,
            created_by=user.id,
        )
        db.add(doc)
        db.flush()
        next_version = 1

    stored = StoredFile(
        document_id=doc.id,
        version_num=next_version,
        original_filename=filename,
        mime_type=mime_type,
        size_bytes=len(data),
        sha256_hash=sha256_hex,
        encrypted_path=encrypted_path,
        uploaded_by=user.id,
    )
    db.add(stored)
    log_audit(
        db,
        case_id=case_id,
        actor_user_id=user.id,
        action="document.uploaded",
        resource_type="document",
        resource_id=doc.id,
        metadata={"version_num": next_version, "mime_type": mime_type},
    )
    db.commit()
    return {"document_id": doc.id, "stored_file_id": stored.id, "version_num": next_version}


@router.patch("/documents/{doc_id}")
def update_document(
    doc_id: str,
    payload: UpdateDocumentRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    doc = db.get(Document, doc_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=GENERIC_DENIAL)
    require_case_access(db, user, doc.case_id, "manage_folders")

    if payload.title is not None:
        doc.title = payload.title.strip()
    if payload.clear_folder:
        doc.folder_id = None
    elif payload.folder_id is not None:
        folder = db.get(Folder, payload.folder_id)
        if not folder or folder.case_id != doc.case_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target folder not found")
        doc.folder_id = payload.folder_id

    db.commit()
    return {"id": doc.id, "title": doc.title, "folder_id": doc.folder_id}


@router.get("/cases/{case_id}/search")
def search_case_documents(
    case_id: str,
    q: str,
    response: Response,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    response.headers.update(_no_store_headers())
    require_case_access(db, user, case_id, "search")
    term = q.strip().lower()
    if not term:
        return {"results": []}

    docs = db.scalars(
        select(Document).where(Document.case_id == case_id, Document.archived_at.is_(None))
    ).all()

    results = []
    for doc in docs:
        matched_in = []
        if term in doc.title.lower():
            matched_in.append("title")
        if doc.stored_files:
            latest = doc.stored_files[-1]
            try:
                raw = read_decrypted_file(latest.encrypted_path)
                text = _extract_searchable_text(latest.mime_type, raw)
                if term in text.lower():
                    matched_in.append("content")
            except Exception:
                pass
        if matched_in:
            results.append({"document_id": doc.id, "title": doc.title, "matched_in": matched_in})

    return {"results": results}


@router.get("/documents/{doc_id}/preview")
def preview_document(
    doc_id: str,
    file_id: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    doc = db.get(Document, doc_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=GENERIC_DENIAL)
    require_case_access(db, user, doc.case_id, "preview")

    if not doc.stored_files:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No file stored for this document")

    sf = next((f for f in doc.stored_files if f.id == file_id), None) if file_id else doc.stored_files[-1]
    if not sf:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Requested file version not found")

    raw = read_decrypted_file(sf.encrypted_path)
    return Response(
        content=raw,
        media_type=sf.mime_type,
        headers=_no_store_headers({"Content-Disposition": f'inline; filename="{sf.original_filename}"'}),
    )


@router.get("/documents/{doc_id}/download")
def download_document(
    doc_id: str,
    file_id: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    doc = db.get(Document, doc_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=GENERIC_DENIAL)
    require_case_access(db, user, doc.case_id, "download")

    if not doc.stored_files:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No file stored for this document")

    sf = next((f for f in doc.stored_files if f.id == file_id), None) if file_id else doc.stored_files[-1]
    if not sf:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Requested file version not found")

    raw = read_decrypted_file(sf.encrypted_path)
    log_audit(
        db,
        case_id=doc.case_id,
        actor_user_id=user.id,
        action="document.downloaded",
        resource_type="stored_file",
        resource_id=sf.id,
    )
    db.commit()
    return Response(
        content=raw,
        media_type=sf.mime_type,
        headers=_no_store_headers({"Content-Disposition": f'attachment; filename="{sf.original_filename}"'}),
    )
