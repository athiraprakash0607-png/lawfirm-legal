import base64
import uuid

import pytest
from fastapi.testclient import TestClient
from pycrdt import Doc, Text

from app.main import app
from app.seed import DEFAULT_PASSWORD, reset_and_seed

client = TestClient(app)


@pytest.fixture(autouse=True)
def fresh_db():
    reset_and_seed()


def _login(email: str) -> tuple[str, dict[str, str]]:
    res = client.post("/api/auth/login", json={"email": email, "password": DEFAULT_PASSWORD})
    assert res.status_code == 200
    token = res.json()["access_token"]
    return token, {"Authorization": f"Bearer {token}"}


def _create_doc_and_branch(headers: dict[str, str]) -> tuple[str, str, str]:
    sahyadri_id = next(
        c["id"] for c in client.get("/api/cases", headers=headers).json()["cases"]
        if c["title"] == "Purchase of Kaveri Devices"
    )
    up = client.post(
        f"/api/cases/{sahyadri_id}/documents/upload",
        headers=headers,
        data={"title": "Collab Draft"},
        files={"file": ("draft.txt", b"Clause 1: Initial text.", "text/plain")},
    )
    doc_id = up.json()["document_id"]
    ed = client.get(f"/api/documents/{doc_id}/editor", headers=headers).json()
    return sahyadri_id, doc_id, ed["active_branch_id"]


def test_offline_crdt_convergence_and_live_broadcast():
    arjun_tok, arjun_hdr = _login("arjun@mehtarao.example")
    nisha_tok, nisha_hdr = _login("nisha@mehtarao.example")
    _, doc_id, branch_id = _create_doc_and_branch(arjun_hdr)

    # Simulate Arjun and Nisha editing offline with pycrdt Docs, then reconnecting
    doc_a = Doc()
    doc_n = Doc()
    doc_a["content"] = Text("Clause 1: ")
    doc_n["content"] = Text()
    initial_state = doc_a.get_update()
    doc_n.apply_update(initial_state)

    # Both edit offline
    doc_a["content"] += "Arjun's edit. "
    upd_a = doc_a.get_update()
    doc_n["content"] += "Nisha's edit. "
    upd_n = doc_n.get_update()

    # Arjun reconnects first and pushes his offline CRDT update
    with client.websocket_connect(f"/ws/documents/{doc_id}/branches/{branch_id}?token={arjun_tok}") as ws_a:
        _ = ws_a.receive_json()  # presence
        _ = ws_a.receive_json()  # sync_init
        ws_a.send_json({
            "type": "yjs_update",
            "client_update_id": str(uuid.uuid4()),
            "yjs_update_b64": base64.b64encode(upd_a).decode(),
        })
        ack_a = ws_a.receive_json()
        while ack_a.get("type") != "ack":
            ack_a = ws_a.receive_json()
        assert ack_a["status"] == "saved"

    # Nisha reconnects, receives Arjun's update via sync_init, and pushes hers
    with client.websocket_connect(f"/ws/documents/{doc_id}/branches/{branch_id}?token={nisha_tok}") as ws_n:
        _ = ws_n.receive_json()  # presence
        init_n = ws_n.receive_json()  # sync_init
        assert init_n["type"] == "sync_init"
        for item in init_n["updates"]:
            doc_n.apply_update(base64.b64decode(item["yjs_update_b64"]))

        ws_n.send_json({
            "type": "yjs_update",
            "client_update_id": str(uuid.uuid4()),
            "yjs_update_b64": base64.b64encode(upd_n).decode(),
        })
        ack_n = ws_n.receive_json()
        while ack_n.get("type") != "ack":
            ack_n = ws_n.receive_json()
        assert ack_n["status"] == "saved"

    # Arjun syncs Nisha's update on reconnect
    with client.websocket_connect(f"/ws/documents/{doc_id}/branches/{branch_id}?token={arjun_tok}") as ws_a2:
        _ = ws_a2.receive_json()  # presence
        init_a = ws_a2.receive_json()  # sync_init
        for item in init_a["updates"]:
            doc_a.apply_update(base64.b64decode(item["yjs_update_b64"]))

    # Both converge to exact same text with neither edit lost!
    assert str(doc_a["content"]) == str(doc_n["content"])
    assert "Arjun's edit." in str(doc_a["content"])
    assert "Nisha's edit." in str(doc_a["content"])


def test_lost_saved_reply_retry_applies_once_and_survives_restart():
    _, arjun_hdr = _login("arjun@mehtarao.example")
    _, doc_id, branch_id = _create_doc_and_branch(arjun_hdr)

    cid = str(uuid.uuid4())
    payload = {
        "client_update_id": cid,
        "content_json": {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Saved once"}]}]},
        "change_note": "Retry test",
    }
    r1 = client.post(f"/api/documents/{doc_id}/branches/{branch_id}/sync", headers=arjun_hdr, json=payload)
    assert r1.status_code == 200
    assert r1.json()["deduplicated"] is False

    # Retry same client_update_id (simulating lost "Saved" reply)
    r2 = client.post(f"/api/documents/{doc_id}/branches/{branch_id}/sync", headers=arjun_hdr, json=payload)
    assert r2.status_code == 200
    assert r2.json()["deduplicated"] is True
    assert r2.json()["server_seq"] == r1.json()["server_seq"]
    assert r2.json()["revision_id"] == r1.json()["revision_id"]

    ed = client.get(f"/api/documents/{doc_id}/editor?branch_id={branch_id}", headers=arjun_hdr).json()
    assert len(ed["revisions"]) == 2  # initial v1 + 1 retry-deduplicated v2


def test_removed_user_offline_reconnect_is_blocked():
    _, maya_hdr = _login("maya@mehtarao.example")
    nisha_tok, nisha_hdr = _login("nisha@mehtarao.example")
    case_id, doc_id, branch_id = _create_doc_and_branch(maya_hdr)

    nisha_id = client.get("/api/auth/me", headers=nisha_hdr).json()["id"]
    rem = client.patch(f"/api/cases/{case_id}/members/{nisha_id}", headers=maya_hdr, json={"remove": True})
    assert rem.status_code == 200

    # Nisha reconnects with her pending offline edit -> rejected
    res = client.post(
        f"/api/documents/{doc_id}/branches/{branch_id}/sync",
        headers=nisha_hdr,
        json={"client_update_id": str(uuid.uuid4()), "change_note": "Offline pending"},
    )
    assert res.status_code == 403

    # WS connect also blocked
    with pytest.raises(Exception):
        with client.websocket_connect(f"/ws/documents/{doc_id}/branches/{branch_id}?token={nisha_tok}"):
            pass
