import json
import re
from pathlib import Path

import pymupdf
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.encryption import read_decrypted_file
from app.models.editor import ReviewFinding, SourceCitation
from app.models.workspace import Document, StoredFile
from app.services.docx_service import docx_bytes_to_tiptap, extract_plain_blocks

DATE_RE = re.compile(
    r"(?:(?:effective\s+date|takes\s+effect\s+on)[^.\n]{0,80}?(\d{1,2}\s+[A-Za-z]+\s+\d{4})|(\d{1,2}\s+[A-Za-z]+\s+\d{4})[^.\n]{0,40}?effective\s+date)",
    re.IGNORECASE,
)
CAP_RE = re.compile(
    r"(?:(?:liability\s+cap|maximum\s+liability|aggregate\s+liability(?:\s+under\s+this\s+agreement)?\s+(?:shall\s+)?not\s+exceed)[^.\n]{0,80}?((?:INR|Rs\.?|₹)\s*[\d,]+)|((?:INR|Rs\.?|₹)\s*[\d,]+)[^.\n]{0,40}?liability\s+cap)",
    re.IGNORECASE,
)
NOTICE_RE = re.compile(
    r"(\d+\s+days?)\s+(?:of\s+)?(?:advance\s+)?(?:written\s+)?notice|no\s+notice\s+period\s+has\s+been\s+agreed",
    re.IGNORECASE,
)


def extract_segments_from_stored_file(sf: StoredFile) -> list[dict]:
    """Return [{page_num, clause_label, text}] from decrypted PDF or DOCX."""
    raw = read_decrypted_file(sf.encrypted_path)
    segments: list[dict] = []
    if sf.mime_type == "application/pdf":
        with pymupdf.open(stream=raw, filetype="pdf") as pdf:
            for idx, page in enumerate(pdf, start=1):
                for line in page.get_text("text").splitlines():
                    cleaned = line.strip()
                    if cleaned:
                        segments.append({"page_num": idx, "clause_label": f"Page {idx}", "text": cleaned})
    elif sf.mime_type.endswith("wordprocessingml.document"):
        tiptap = docx_bytes_to_tiptap(raw)
        for idx, blk in enumerate(extract_plain_blocks(tiptap), start=1):
            if blk["text"].strip():
                segments.append({"page_num": None, "clause_label": f"Clause/Paragraph {idx}", "text": blk["text"].strip()})
    else:
        text = raw.decode("utf-8", errors="replace")
        for idx, line in enumerate(text.splitlines(), start=1):
            if line.strip():
                segments.append({"page_num": None, "clause_label": f"Line {idx}", "text": line.strip()})
    return segments


def get_citation_status(db: Session, citation: SourceCitation) -> str:
    doc = db.get(Document, citation.document_id)
    sf = db.get(StoredFile, citation.stored_file_id)
    if not doc or not sf or doc.archived_at is not None or not Path(sf.encrypted_path).exists():
        return "source_unavailable"
    latest_version = max((f.version_num for f in doc.stored_files), default=sf.version_num)
    if sf.version_num < latest_version:
        return "older_version"
    return "current"


def build_case_review_findings(db: Session, case_id: str) -> list[ReviewFinding]:
    """Scan active case documents to extract Effective date, Liability cap, and Notice period."""
    docs = db.scalars(select(Document).where(Document.case_id == case_id, Document.archived_at.is_(None))).all()
    existing_findings = {
        rf.field_key: rf
        for rf in db.scalars(select(ReviewFinding).where(ReviewFinding.case_id == case_id)).all()
    }

    found: dict[str, list[dict]] = {"effective_date": [], "liability_cap": [], "notice_period": []}

    for doc in docs:
        if not doc.stored_files:
            continue
        sf = doc.stored_files[-1]
        try:
            segments = extract_segments_from_stored_file(sf)
        except Exception:
            continue

        for seg in segments:
            text = seg["text"]
            for key, pattern in [("effective_date", DATE_RE), ("liability_cap", CAP_RE), ("notice_period", NOTICE_RE)]:
                m = pattern.search(text)
                if not m:
                    continue
                if key == "notice_period" and m.group(1) is None:
                    val = "Not agreed"
                else:
                    val = next((g for g in m.groups() if g is not None), "").strip()

                cit = db.scalar(
                    select(SourceCitation).where(
                        SourceCitation.case_id == case_id,
                        SourceCitation.stored_file_id == sf.id,
                        SourceCitation.excerpt_text == text,
                    )
                )
                if not cit:
                    cit = SourceCitation(
                        case_id=case_id,
                        document_id=doc.id,
                        stored_file_id=sf.id,
                        file_version_num=sf.version_num,
                        page_num=seg["page_num"],
                        clause_label=seg["clause_label"],
                        excerpt_text=text,
                    )
                    db.add(cit)
                    db.flush()

                found[key].append(
                    {
                        "document_id": doc.id,
                        "document_title": doc.title,
                        "stored_file_id": sf.id,
                        "citation_id": cit.id,
                        "clause_label": seg["clause_label"],
                        "value": val,
                        "excerpt": text,
                    }
                )

    labels = {
        "effective_date": "Effective date",
        "liability_cap": "Liability cap",
        "notice_period": "Notice period",
    }

    results: list[ReviewFinding] = []
    for key, label in labels.items():
        entries = found[key]
        distinct_vals = {e["value"] for e in entries if e["value"] != "Not agreed"}
        if key == "notice_period" and not distinct_vals:
            status_str = "Unknown"
        elif len(distinct_vals) > 1:
            status_str = "Different values — needs review"
        elif len(distinct_vals) == 1:
            status_str = "Consistent"
        else:
            status_str = "Unknown"

        rf = existing_findings.get(key)
        if not rf:
            rf = ReviewFinding(case_id=case_id, field_key=key, field_label=label)
            db.add(rf)
        rf.values_summary_json = json.dumps(entries, ensure_ascii=False)
        if rf.lawyer_correction_value:
            rf.review_status = f"{status_str} (Lawyer correction entered — not partner approval)"
        else:
            rf.review_status = status_str
        results.append(rf)

    db.commit()
    return results
