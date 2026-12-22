import hashlib
import io
import json
import uuid
from typing import Any

from docx import Document as DocxDocument
from docx.oxml.ns import qn


def canonical_hash(content_json: dict[str, Any]) -> str:
    serialized = json.dumps(content_json, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def ensure_block_ids(doc_json: dict[str, Any]) -> dict[str, Any]:
    """Ensure every top-level block and list item in TipTap JSON has a stable block_id."""
    nodes = doc_json.get("content", [])
    for node in nodes:
        attrs = node.setdefault("attrs", {})
        if not attrs.get("block_id"):
            attrs["block_id"] = str(uuid.uuid4())
        if node.get("type") in {"bulletList", "orderedList"}:
            for item in node.get("content", []):
                i_attrs = item.setdefault("attrs", {})
                if not i_attrs.get("block_id"):
                    i_attrs["block_id"] = str(uuid.uuid4())
    return doc_json


def extract_plain_blocks(doc_json: dict[str, Any]) -> list[dict[str, str]]:
    """Flatten TipTap JSON into [{block_id, type, text}] for search, comments, and 3-way merge."""
    result: list[dict[str, str]] = []

    def _collect_text(node: dict[str, Any]) -> str:
        if node.get("type") == "text":
            return node.get("text", "")
        return "".join(_collect_text(c) for c in node.get("content", []))

    for node in doc_json.get("content", []):
        ntype = node.get("type", "paragraph")
        if ntype in {"bulletList", "orderedList"}:
            for item in node.get("content", []):
                bid = item.get("attrs", {}).get("block_id") or node.get("attrs", {}).get("block_id") or ""
                result.append({"block_id": bid, "type": ntype, "text": _collect_text(item)})
        else:
            bid = node.get("attrs", {}).get("block_id") or ""
            result.append({"block_id": bid, "type": ntype, "text": _collect_text(node)})
    return result


def _is_list_paragraph(para) -> tuple[bool, bool]:
    """Return (is_list, is_ordered) by inspecting style name and XML numbering properties."""
    style_name = (para.style.name or "").lower() if para.style else ""
    if "bullet" in style_name:
        return True, False
    if "number" in style_name:
        return True, True
    pPr = para._p.pPr
    if pPr is not None and pPr.numPr is not None:
        # Check numId / ilvl; default ordered if style hints number, else bullet unless decimal
        return True, ("list number" in style_name or "decimal" in style_name)
    return False, False


def _runs_to_tiptap_content(para) -> list[dict[str, Any]]:
    content: list[dict[str, Any]] = []
    for run in para.runs:
        text = run.text
        if not text:
            continue
        marks = []
        if run.bold:
            marks.append({"type": "bold"})
        if run.italic:
            marks.append({"type": "italic"})
        node: dict[str, Any] = {"type": "text", "text": text}
        if marks:
            node["marks"] = marks
        content.append(node)
    return content


def docx_bytes_to_tiptap(data: bytes) -> dict[str, Any]:
    """Import DOCX into TipTap ProseMirror JSON preserving headings, lists, bold, italic, and Hindi."""
    doc = DocxDocument(io.BytesIO(data))
    nodes: list[dict[str, Any]] = []
    active_list: dict[str, Any] | None = None

    for para in doc.paragraphs:
        if not para.text.strip() and not para.runs:
            active_list = None
            continue

        style_name = (para.style.name or "") if para.style else ""
        is_list, is_ordered = _is_list_paragraph(para)
        inline = _runs_to_tiptap_content(para)

        if is_list:
            list_type = "orderedList" if is_ordered else "bulletList"
            if not active_list or active_list["type"] != list_type:
                active_list = {"type": list_type, "attrs": {"block_id": str(uuid.uuid4())}, "content": []}
                nodes.append(active_list)
            active_list["content"].append(
                {
                    "type": "listItem",
                    "attrs": {"block_id": str(uuid.uuid4())},
                    "content": [{"type": "paragraph", "content": inline}] if inline else [{"type": "paragraph"}],
                }
            )
            continue

        active_list = None
        if style_name.startswith("Heading"):
            try:
                level = max(1, min(3, int(style_name.split()[-1])))
            except ValueError:
                level = 1
            nodes.append(
                {
                    "type": "heading",
                    "attrs": {"level": level, "block_id": str(uuid.uuid4())},
                    "content": inline,
                }
            )
        else:
            nodes.append(
                {
                    "type": "paragraph",
                    "attrs": {"block_id": str(uuid.uuid4())},
                    "content": inline,
                }
            )

    if not nodes:
        nodes.append({"type": "paragraph", "attrs": {"block_id": str(uuid.uuid4())}})

    return {"type": "doc", "content": nodes}


def _write_tiptap_inline_runs(para, inline_nodes: list[dict[str, Any]]) -> None:
    for node in inline_nodes:
        if node.get("type") != "text":
            continue
        text = node.get("text", "")
        if not text:
            continue
        run = para.add_run(text)
        marks = {m.get("type") for m in node.get("marks", [])}
        if "bold" in marks:
            run.bold = True
        if "italic" in marks:
            run.italic = True
        # Ensure Devanagari/Hindi renders cleanly across platforms
        rPr = run._r.get_or_add_rPr()
        rFonts = rPr.find(qn("w:rFonts"))
        if rFonts is None:
            from docx.oxml import OxmlElement
            rFonts = OxmlElement("w:rFonts")
            rPr.append(rFonts)
        rFonts.set(qn("w:cs"), "Noto Sans Devanagari")


def tiptap_to_docx_bytes(doc_json: dict[str, Any]) -> bytes:
    """Export TipTap JSON back to DOCX preserving headings, bullets, numbering, bold, italic, and Hindi."""
    doc = DocxDocument()

    for node in doc_json.get("content", []):
        ntype = node.get("type")
        if ntype == "heading":
            level = int(node.get("attrs", {}).get("level", 1))
            para = doc.add_heading(level=max(1, min(3, level)))
            _write_tiptap_inline_runs(para, node.get("content", []))
        elif ntype in {"bulletList", "orderedList"}:
            style = "List Bullet" if ntype == "bulletList" else "List Number"
            for item in node.get("content", []):
                for inner in item.get("content", []):
                    para = doc.add_paragraph(style=style)
                    _write_tiptap_inline_runs(para, inner.get("content", []))
        elif ntype == "paragraph":
            para = doc.add_paragraph()
            _write_tiptap_inline_runs(para, node.get("content", []))

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
