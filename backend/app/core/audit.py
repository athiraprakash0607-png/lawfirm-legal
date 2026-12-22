import json
from sqlalchemy.orm import Session

from app.models.workspace import AuditLog


def log_audit(
    db: Session,
    *,
    case_id: str | None,
    actor_user_id: str | None,
    action: str,
    resource_type: str,
    resource_id: str,
    metadata: dict | None = None,
) -> None:
    """Write an attributable audit record without sensitive document text or secrets."""
    entry = AuditLog(
        case_id=case_id,
        actor_user_id=actor_user_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        metadata_json=json.dumps(metadata or {}, default=str),
    )
    db.add(entry)
