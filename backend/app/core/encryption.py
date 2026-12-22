import base64
import hashlib
import os
import uuid
from pathlib import Path

from cryptography.fernet import Fernet
from fastapi import HTTPException, status

from app.config import settings

ALLOWED_EXTENSIONS = {".docx", ".pdf", ".txt"}


def _get_fernet() -> Fernet:
    raw_key = settings.file_encryption_key.strip()
    if raw_key:
        return Fernet(raw_key.encode("utf-8"))
    # Deterministic dev-only fallback derived from jwt_secret when FILE_ENCRYPTION_KEY is unset
    digest = hashlib.sha256(settings.jwt_secret.encode("utf-8")).digest()
    derived = base64.urlsafe_b64encode(digest)
    return Fernet(derived)


def validate_upload_file(filename: str, data: bytes) -> tuple[str, str]:
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type '{ext}'. Allowed: .docx, .pdf, .txt",
        )

    max_bytes = settings.max_upload_mb * 1024 * 1024
    if len(data) == 0 or len(data) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"File size must be between 1 byte and {settings.max_upload_mb} MB",
        )

    if ext == ".pdf":
        if not data.startswith(b"%PDF"):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid PDF file header")
        return "application/pdf", ext
    if ext == ".docx":
        if not data.startswith(b"PK\x03\x04"):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid DOCX archive header")
        return "application/vnd.openxmlformats-officedocument.wordprocessingml.document", ext
    return "text/plain", ext


def encrypt_and_store_file(data: bytes) -> tuple[str, str]:
    storage_dir = Path(settings.upload_storage_dir)
    storage_dir.mkdir(parents=True, exist_ok=True)
    sha256_hex = hashlib.sha256(data).hexdigest()
    encrypted_bytes = _get_fernet().encrypt(data)
    out_path = storage_dir / f"{uuid.uuid4()}.enc"
    out_path.write_bytes(encrypted_bytes)
    return str(out_path), sha256_hex


def read_decrypted_file(encrypted_path: str) -> bytes:
    path = Path(encrypted_path)
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stored source file unavailable")
    encrypted_bytes = path.read_bytes()
    return _get_fernet().decrypt(encrypted_bytes)
