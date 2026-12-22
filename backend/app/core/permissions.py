from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.workspace import Case, CaseMembership, FirmMembership, User

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "partner": {
        "read",
        "search",
        "preview",
        "download",
        "comment",
        "edit",
        "upload",
        "manage_folders",
        "create_branch",
        "request_review",
        "approve",
        "merge",
        "manage_members",
        "manage_context",
        "ai_rewrite",
    },
    "editor": {
        "read",
        "search",
        "preview",
        "download",
        "comment",
        "edit",
        "upload",
        "manage_folders",
        "create_branch",
        "request_review",
        "manage_context",
        "ai_rewrite",
    },
    "reviewer": {
        "read",
        "search",
        "preview",
        "download",
        "comment",
    },
}

GENERIC_DENIAL = "Resource not found or access denied"


def require_case_access(
    db: Session,
    user: User,
    case_id: str,
    action: str = "read",
) -> tuple[Case, CaseMembership]:
    """Central server-side gatekeeper checking BOTH firm membership and active case permission."""
    case = db.get(Case, case_id)
    if not case:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=GENERIC_DENIAL)

    firm_member = db.scalar(
        select(FirmMembership).where(
            FirmMembership.firm_id == case.firm_id,
            FirmMembership.user_id == user.id,
        )
    )
    if not firm_member:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=GENERIC_DENIAL)

    membership = db.scalar(
        select(CaseMembership).where(
            CaseMembership.case_id == case_id,
            CaseMembership.user_id == user.id,
            CaseMembership.revoked_at.is_(None),
        )
    )
    if not membership:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=GENERIC_DENIAL)

    allowed_actions = ROLE_PERMISSIONS.get(membership.role, set())
    if action not in allowed_actions:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=GENERIC_DENIAL)

    return case, membership
