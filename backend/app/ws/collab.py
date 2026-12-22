import json
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.auth import get_current_user, get_user_from_token
from app.core.permissions import GENERIC_DENIAL, require_case_access
from app.db import SessionLocal, get_db
from app.models.collab import DocUpdate
from app.models.editor import Branch, Revision
from app.models.workspace import Document, User
from app.services.docx_service import canonical_hash, ensure_block_ids

router = APIRouter(tags=["realtime"])


@dataclass
class RoomConnection:
    websocket: WebSocket
    user_id: str
    full_name: str
    role: str
    case_id: str


class RoomManager:
    def __init__(self) -> None:
        self.rooms: dict[str, list[RoomConnection]] = {}

    def _room_key(self, doc_id: str, branch_id: str) -> str:
        return f"{doc_id}:{branch_id}"

    async def connect(self, doc_id: str, branch_id: str, conn: RoomConnection) -> None:
        await conn.websocket.accept()
        key = self._room_key(doc_id, branch_id)
        self.rooms.setdefault(key, []).append(conn)
        await self.broadcast_presence(doc_id, branch_id)

    def disconnect(self, doc_id: str, branch_id: str, conn: RoomConnection) -> None:
        key = self._room_key(doc_id, branch_id)
        conns = self.rooms.get(key, [])
        if conn in conns:
            conns.remove(conn)
        if not conns and key in self.rooms:
            del self.rooms[key]

    async def broadcast_presence(self, doc_id: str, branch_id: str) -> None:
        key = self._room_key(doc_id, branch_id)
        conns = list(self.rooms.get(key, []))
        unique_users = {}
        for c in conns:
            unique_users[c.user_id] = {"user_id": c.user_id, "full_name": c.full_name, "role": c.role}
        payload = json.dumps({"type": "presence", "users": list(unique_users.values())})
        for c in conns:
            try:
                await c.websocket.send_text(payload)
            except Exception:
                pass

    async def broadcast_to_others(self, doc_id: str, branch_id: str, sender: RoomConnection, message: dict[str, Any]) -> None:
        key = self._room_key(doc_id, branch_id)
        payload = json.dumps(message)
        for c in list(self.rooms.get(key, [])):
            if c is sender:
                continue
            try:
                await c.websocket.send_text(payload)
            except Exception:
                pass

    async def disconnect_user_from_case(self, case_id: str, user_id: str) -> None:
        for key, conns in list(self.rooms.items()):
            for c in list(conns):
                if c.case_id == case_id and c.user_id == user_id:
                    try:
                        await c.websocket.send_text(
                            json.dumps({"type": "error", "code": 4403, "detail": "Access removed — pending edits not saved"})
                        )
                        await c.websocket.close(code=4403)
                    except Exception:
                        pass
                    conns.remove(c)
            if not conns and key in self.rooms:
                del self.rooms[key]


ws_manager = RoomManager()


def _apply_idempotent_update(
    db: Session,
    *,
    doc: Document,
    branch: Branch,
    user: User,
    client_update_id: str,
    yjs_update_b64: str = "",
    content_json: dict[str, Any] | None = None,
    change_note: str = "Real-time edit",
) -> dict[str, Any]:
    existing = db.scalar(
        select(DocUpdate).where(
            DocUpdate.document_id == doc.id,
            DocUpdate.branch_id == branch.id,
            DocUpdate.client_update_id == client_update_id,
        )
    )
    if existing:
        return {
            "status": "saved",
            "deduplicated": True,
            "server_seq": existing.server_seq,
            "revision_id": existing.revision_id,
        }

    max_seq = db.scalar(
        select(func.coalesce(func.max(DocUpdate.server_seq), 0)).where(
            DocUpdate.document_id == doc.id,
            DocUpdate.branch_id == branch.id,
        )
    )
    next_seq = int(max_seq or 0) + 1

    revision_id: str | None = None
    if content_json is not None:
        prev_rev = db.get(Revision, branch.head_revision_id) if branch.head_revision_id else None
        next_ver = (prev_rev.version_num + 1) if prev_rev else 1
        normalized = ensure_block_ids(content_json)
        rev = Revision(
            document_id=doc.id,
            branch_id=branch.id,
            version_num=next_ver,
            author_id=user.id,
            change_note=change_note,
            content_json=json.dumps(normalized, ensure_ascii=False),
            content_hash=canonical_hash(normalized),
            parent_revision_ids=json.dumps([prev_rev.id] if prev_rev else []),
        )
        db.add(rev)
        db.flush()
        branch.head_revision_id = rev.id
        revision_id = rev.id

    upd = DocUpdate(
        document_id=doc.id,
        branch_id=branch.id,
        client_update_id=client_update_id,
        author_id=user.id,
        server_seq=next_seq,
        yjs_update_b64=yjs_update_b64,
        revision_id=revision_id,
    )
    db.add(upd)
    db.commit()
    return {
        "status": "saved",
        "deduplicated": False,
        "server_seq": next_seq,
        "revision_id": revision_id,
    }


@router.websocket("/ws/documents/{doc_id}/branches/{branch_id}")
async def document_collab_ws(websocket: WebSocket, doc_id: str, branch_id: str, token: str):
    db = SessionLocal()
    try:
        try:
            user = get_user_from_token(db, token)
            doc = db.get(Document, doc_id)
            if not doc:
                await websocket.close(code=4403)
                return
            _, mem = require_case_access(db, user, doc.case_id, "read")
            branch = db.get(Branch, branch_id)
            if not branch or branch.document_id != doc_id:
                await websocket.close(code=4404)
                return
        except HTTPException:
            await websocket.close(code=4403)
            return

        conn = RoomConnection(
            websocket=websocket,
            user_id=user.id,
            full_name=user.full_name,
            role=mem.role,
            case_id=doc.case_id,
        )
        await ws_manager.connect(doc_id, branch_id, conn)

        # Send initial Yjs updates for this branch so reconnecting clients catch up
        updates = db.scalars(
            select(DocUpdate)
            .where(DocUpdate.document_id == doc_id, DocUpdate.branch_id == branch_id)
            .order_by(DocUpdate.server_seq.asc())
        ).all()
        await websocket.send_text(
            json.dumps(
                {
                    "type": "sync_init",
                    "updates": [
                        {"server_seq": u.server_seq, "yjs_update_b64": u.yjs_update_b64, "author_id": u.author_id}
                        for u in updates
                        if u.yjs_update_b64
                    ],
                }
            )
        )
    finally:
        db.close()

    try:
        while True:
            raw_msg = await websocket.receive_text()
            msg = json.loads(raw_msg)
            msg_type = msg.get("type")

            if msg_type in {"yjs_update", "content_update"}:
                step_db = SessionLocal()
                try:
                    try:
                        fresh_user = get_user_from_token(step_db, token)
                        fresh_doc = step_db.get(Document, doc_id)
                        fresh_branch = step_db.get(Branch, branch_id)
                        if not fresh_doc or not fresh_branch or fresh_branch.document_id != doc_id:
                            await websocket.close(code=4403)
                            return
                        require_case_access(step_db, fresh_user, fresh_doc.case_id, "edit")
                    except HTTPException:
                        await websocket.send_text(
                            json.dumps(
                                {
                                    "type": "error",
                                    "code": 4403,
                                    "detail": "Access removed — pending edit was NOT saved",
                                }
                            )
                        )
                        await websocket.close(code=4403)
                        return

                    client_update_id = msg.get("client_update_id")
                    if not client_update_id:
                        continue
                    ack = _apply_idempotent_update(
                        step_db,
                        doc=fresh_doc,
                        branch=fresh_branch,
                        user=fresh_user,
                        client_update_id=client_update_id,
                        yjs_update_b64=msg.get("yjs_update_b64", ""),
                        content_json=msg.get("content_json"),
                        change_note=msg.get("change_note", "Collaborative edit"),
                    )
                finally:
                    step_db.close()

                await websocket.send_text(
                    json.dumps({"type": "ack", "client_update_id": client_update_id, **ack})
                )
                if not ack["deduplicated"]:
                    await ws_manager.broadcast_to_others(
                        doc_id,
                        branch_id,
                        conn,
                        {
                            "type": msg_type,
                            "author_id": conn.user_id,
                            "author_name": conn.full_name,
                            "server_seq": ack["server_seq"],
                            "yjs_update_b64": msg.get("yjs_update_b64", ""),
                            "content_json": msg.get("content_json"),
                            "sent_at_ms": msg.get("sent_at_ms"),
                        },
                    )
    except WebSocketDisconnect:
        pass
    finally:
        ws_manager.disconnect(doc_id, branch_id, conn)
        await ws_manager.broadcast_presence(doc_id, branch_id)


class SyncUpdateRequest(BaseModel):
    client_update_id: str
    yjs_update_b64: str = ""
    content_json: dict[str, Any] | None = None
    change_note: str = "Synced edit"


@router.post("/api/documents/{doc_id}/branches/{branch_id}/sync")
def sync_update_http(
    doc_id: str,
    branch_id: str,
    payload: SyncUpdateRequest,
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

    return _apply_idempotent_update(
        db,
        doc=doc,
        branch=branch,
        user=user,
        client_update_id=payload.client_update_id,
        yjs_update_b64=payload.yjs_update_b64,
        content_json=payload.content_json,
        change_note=payload.change_note,
    )
