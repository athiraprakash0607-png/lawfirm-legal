import json
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit import log_audit
from app.core.auth import get_current_user
from app.core.encryption import read_decrypted_file
from app.core.permissions import GENERIC_DENIAL, require_case_access
from app.db import get_db
from app.models.editor import Branch, Comment, ReviewFinding, Revision, SourceCitation
from app.models.workspace import Document, StoredFile, User
from app.services.docx_service import (
    canonical_hash,
    docx_bytes_to_tiptap,
    ensure_block_ids,
    extract_plain_blocks,
    tiptap_to_docx_bytes,
)
from app.services.extract_service import (
    build_case_review_findings,
    extract_segments_from_stored_file,
    get_citation_status,
)

router = APIRouter(prefix="/api", tags=["editor"])


def _ensure_default_branch_and_revision(db: Session, doc: Document, actor_id: str | None) -> tuple[Branch, Revision]:
    branch = db.scalar(
        select(Branch).where(Branch.document_id == doc.id, Branch.is_default.is_(True))
    )
    if not branch:
        branch = Branch(document_id=doc.id, name="main", is_default=True, created_by=actor_id)
        db.add(branch)
        db.flush()

    rev = db.get(Revision, branch.head_revision_id) if branch.head_revision_id else None
    if not rev:
        if doc.stored_files and doc.stored_files[0].mime_type.endswith("wordprocessingml.document"):
            raw = read_decrypted_file(doc.stored_files[0].encrypted_path)
            content_json = ensure_block_ids(docx_bytes_to_tiptap(raw))
        else:
            content_json = ensure_block_ids({"type": "doc", "content": [{"type": "paragraph"}]})

        rev = Revision(
            document_id=doc.id,
            branch_id=branch.id,
            version_num=1,
            author_id=actor_id,
            change_note="Initial draft imported",
            content_json=json.dumps(content_json, ensure_ascii=False),
            content_hash=canonical_hash(content_json),
            parent_revision_ids="[]",
        )
        db.add(rev)
        db.flush()
        branch.base_revision_id = rev.id
        branch.head_revision_id = rev.id
        db.commit()
    return branch, rev


def _update_comment_anchors_for_revision(db: Session, branch_id: str, doc_json: dict[str, Any]) -> None:
    blocks = extract_plain_blocks(doc_json)
    block_map = {b["block_id"]: b["text"] for b in blocks if b["block_id"]}
    comments = db.scalars(select(Comment).where(Comment.branch_id == branch_id)).all()
    for c in comments:
        if not c.anchor_block_id:
            continue
        if c.anchor_block_id in block_map:
            current_text = block_map[c.anchor_block_id]
            if c.anchor_quote and c.anchor_quote not in current_text:
                c.anchor_status = "moved"
            else:
                c.anchor_status = "attached"
        else:
            # Paragraph deleted: retain comment and mark unresolved (never attach to unrelated text)
            c.anchor_status = "unresolved"


class SaveRevisionRequest(BaseModel):
    content_json: dict[str, Any]
    change_note: str = "Saved edit"


class CreateCommentRequest(BaseModel):
    branch_id: str
    body: str
    anchor_block_id: str | None = None
    anchor_quote: str = ""


class UpdateCommentRequest(BaseModel):
    status: str  # open | resolved


class LawyerCorrectionRequest(BaseModel):
    value: str
    note: str = ""


@router.get("/documents/{doc_id}/editor")
def get_document_editor(
    doc_id: str,
    branch_id: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    doc = db.get(Document, doc_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=GENERIC_DENIAL)
    _, mem = require_case_access(db, user, doc.case_id, "read")

    default_branch, default_rev = _ensure_default_branch_and_revision(db, doc, user.id)
    branches = db.scalars(select(Branch).where(Branch.document_id == doc_id).order_by(Branch.created_at)).all()
    active_branch = next((b for b in branches if b.id == branch_id), default_branch)
    head_rev = db.get(Revision, active_branch.head_revision_id) if active_branch.head_revision_id else default_rev

    revisions = db.scalars(
        select(Revision).where(Revision.branch_id == active_branch.id).order_by(Revision.version_num.desc())
    ).all()
    comments = db.scalars(
        select(Comment).where(Comment.branch_id == active_branch.id).order_by(Comment.created_at.desc())
    ).all()

    return {
        "document": {"id": doc.id, "case_id": doc.case_id, "title": doc.title, "doc_kind": doc.doc_kind},
        "my_role": mem.role,
        "branches": [
            {
                "id": b.id,
                "name": b.name,
                "is_default": b.is_default,
                "head_revision_id": b.head_revision_id,
                "base_revision_id": b.base_revision_id,
            }
            for b in branches
        ],
        "active_branch_id": active_branch.id,
        "head_revision": {
            "id": head_rev.id,
            "version_num": head_rev.version_num,
            "change_note": head_rev.change_note,
            "content_json": json.loads(head_rev.content_json),
            "content_hash": head_rev.content_hash,
            "created_at": head_rev.created_at.isoformat(),
        },
        "revisions": [
            {
                "id": r.id,
                "version_num": r.version_num,
                "author_id": r.author_id,
                "change_note": r.change_note,
                "content_hash": r.content_hash,
                "parent_revision_ids": json.loads(r.parent_revision_ids),
                "created_at": r.created_at.isoformat(),
            }
            for r in revisions
        ],
        "comments": [
            {
                "id": c.id,
                "body": c.body,
                "author_id": c.author_id,
                "revision_id": c.revision_id,
                "anchor_block_id": c.anchor_block_id,
                "anchor_quote": c.anchor_quote,
                "anchor_status": c.anchor_status,
                "status": c.status,
                "created_at": c.created_at.isoformat(),
            }
            for c in comments
        ],
        "import_export_note": "Preserves text, headings, bullet/numbered lists, bold, italic, and Hindi. Fonts, margins, and page breaks may differ on export.",
    }


@router.post("/documents/{doc_id}/branches/{branch_id}/revisions")
def save_revision(
    doc_id: str,
    branch_id: str,
    payload: SaveRevisionRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    doc = db.get(Document, doc_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=GENERIC_DENIAL)
    require_case_access(db, user, doc.case_id, "edit")

    branch = db.get(Branch, branch_id)
    if not branch or branch.document_id != doc_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Branch not found")

    prev_rev = db.get(Revision, branch.head_revision_id) if branch.head_revision_id else None
    next_ver = (prev_rev.version_num + 1) if prev_rev else 1
    normalized = ensure_block_ids(payload.content_json)
    c_hash = canonical_hash(normalized)

    rev = Revision(
        document_id=doc_id,
        branch_id=branch.id,
        version_num=next_ver,
        author_id=user.id,
        change_note=payload.change_note.strip() or f"Revision v{next_ver}",
        content_json=json.dumps(normalized, ensure_ascii=False),
        content_hash=c_hash,
        parent_revision_ids=json.dumps([prev_rev.id] if prev_rev else []),
    )
    db.add(rev)
    db.flush()
    branch.head_revision_id = rev.id
    _update_comment_anchors_for_revision(db, branch.id, normalized)

    log_audit(
        db,
        case_id=doc.case_id,
        actor_user_id=user.id,
        action="revision.saved",
        resource_type="revision",
        resource_id=rev.id,
        metadata={"branch_id": branch.id, "version_num": next_ver},
    )
    db.commit()
    return {"revision_id": rev.id, "version_num": rev.version_num, "content_hash": rev.content_hash}


@router.post("/documents/{doc_id}/import-docx")
async def import_docx_to_branch(
    doc_id: str,
    branch_id: str,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    doc = db.get(Document, doc_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=GENERIC_DENIAL)
    require_case_access(db, user, doc.case_id, "edit")

    branch = db.get(Branch, branch_id)
    if not branch or branch.document_id != doc_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Branch not found")

    raw = await file.read()
    content_json = ensure_block_ids(docx_bytes_to_tiptap(raw))
    prev_rev = db.get(Revision, branch.head_revision_id) if branch.head_revision_id else None
    next_ver = (prev_rev.version_num + 1) if prev_rev else 1

    rev = Revision(
        document_id=doc_id,
        branch_id=branch.id,
        version_num=next_ver,
        author_id=user.id,
        change_note=f"Imported DOCX: {file.filename}",
        content_json=json.dumps(content_json, ensure_ascii=False),
        content_hash=canonical_hash(content_json),
        parent_revision_ids=json.dumps([prev_rev.id] if prev_rev else []),
    )
    db.add(rev)
    db.flush()
    branch.head_revision_id = rev.id
    _update_comment_anchors_for_revision(db, branch.id, content_json)
    db.commit()
    return {"revision_id": rev.id, "version_num": rev.version_num, "content_json": content_json}


@router.get("/documents/{doc_id}/export-docx")
def export_branch_docx(
    doc_id: str,
    branch_id: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    doc = db.get(Document, doc_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=GENERIC_DENIAL)
    require_case_access(db, user, doc.case_id, "download")

    default_branch, default_rev = _ensure_default_branch_and_revision(db, doc, user.id)
    branch = db.get(Branch, branch_id) if branch_id else default_branch
    if not branch or branch.document_id != doc_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Branch not found")
    rev = db.get(Revision, branch.head_revision_id) if branch.head_revision_id else default_rev

    docx_bytes = tiptap_to_docx_bytes(json.loads(rev.content_json))
    return Response(
        content=docx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": f'attachment; filename="{doc.title}-{branch.name}-v{rev.version_num}.docx"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/documents/{doc_id}/comments")
def create_comment(
    doc_id: str,
    payload: CreateCommentRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    doc = db.get(Document, doc_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=GENERIC_DENIAL)
    require_case_access(db, user, doc.case_id, "comment")

    branch = db.get(Branch, payload.branch_id)
    if not branch or branch.document_id != doc_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Branch not found")

    c = Comment(
        document_id=doc_id,
        branch_id=branch.id,
        revision_id=branch.head_revision_id,
        author_id=user.id,
        body=payload.body.strip(),
        anchor_block_id=payload.anchor_block_id,
        anchor_quote=payload.anchor_quote,
        anchor_status="attached",
        status="open",
    )
    db.add(c)
    db.flush()
    log_audit(
        db,
        case_id=doc.case_id,
        actor_user_id=user.id,
        action="comment.created",
        resource_type="comment",
        resource_id=c.id,
    )
    db.commit()
    return {"id": c.id, "status": c.status, "anchor_status": c.anchor_status}


@router.patch("/comments/{comment_id}")
def update_comment(
    comment_id: str,
    payload: UpdateCommentRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    c = db.get(Comment, comment_id)
    if not c:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Comment not found")
    doc = db.get(Document, c.document_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=GENERIC_DENIAL)
    require_case_access(db, user, doc.case_id, "comment")

    if payload.status not in {"open", "resolved"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid comment status")
    c.status = payload.status
    db.commit()
    return {"id": c.id, "status": c.status}


@router.get("/cases/{case_id}/review-table")
def get_review_table(
    case_id: str,
    refresh: bool = False,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_case_access(db, user, case_id, "read")
    findings = db.scalars(select(ReviewFinding).where(ReviewFinding.case_id == case_id)).all()
    if refresh or not findings:
        findings = build_case_review_findings(db, case_id)

    rows = []
    for rf in findings:
        entries = json.loads(rf.values_summary_json)
        for e in entries:
            cit = db.get(SourceCitation, e["citation_id"]) if e.get("citation_id") else None
            e["source_status"] = get_citation_status(db, cit) if cit else "source_unavailable"
        rows.append(
            {
                "field_key": rf.field_key,
                "field_label": rf.field_label,
                "entries": entries,
                "review_status": rf.review_status,
                "lawyer_correction_value": rf.lawyer_correction_value,
                "lawyer_correction_note": rf.lawyer_correction_note,
                "is_approved": rf.is_approved,
            }
        )
    return {"rows": rows}


@router.post("/cases/{case_id}/review-table/{field_key}/correction")
def set_lawyer_correction(
    case_id: str,
    field_key: str,
    payload: LawyerCorrectionRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_case_access(db, user, case_id, "edit")
    rf = db.scalar(
        select(ReviewFinding).where(ReviewFinding.case_id == case_id, ReviewFinding.field_key == field_key)
    )
    if not rf:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Review finding not found")

    rf.lawyer_correction_value = payload.value.strip()
    rf.lawyer_correction_note = payload.note.strip()
    rf.lawyer_correction_by = user.id
    rf.is_approved = False  # A lawyer correction is never partner approval
    if "Lawyer correction" not in rf.review_status:
        rf.review_status = f"{rf.review_status} (Lawyer correction entered — not partner approval)"

    log_audit(
        db,
        case_id=case_id,
        actor_user_id=user.id,
        action="review_table.correction",
        resource_type="review_finding",
        resource_id=rf.id,
        metadata={"field_key": field_key},
    )
    db.commit()
    return {"field_key": rf.field_key, "lawyer_correction_value": rf.lawyer_correction_value, "is_approved": False}


@router.get("/citations/{citation_id}")
def get_citation_source(
    citation_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    cit = db.get(SourceCitation, citation_id)
    if not cit:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Citation not found")
    require_case_access(db, user, cit.case_id, "read")

    sf = db.get(StoredFile, cit.stored_file_id)
    doc = db.get(Document, cit.document_id)
    status_label = get_citation_status(db, cit)
    segments = extract_segments_from_stored_file(sf) if sf and status_label != "source_unavailable" else []

    return {
        "citation_id": cit.id,
        "document_id": cit.document_id,
        "document_title": doc.title if doc else "Unavailable",
        "stored_file_id": cit.stored_file_id,
        "file_version_num": cit.file_version_num,
        "source_status": status_label,
        "clause_label": cit.clause_label,
        "excerpt_text": cit.excerpt_text,
        "segments": segments[:80],
    }
