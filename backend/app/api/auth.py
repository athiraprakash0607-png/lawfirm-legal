import hashlib
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit import log_audit
from app.core.auth import create_access_token, get_current_user, hash_password, verify_password
from app.db import get_db
from app.models.workspace import Case, CaseMembership, FirmMembership, Invitation, User

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    email: str
    password: str


class AcceptInviteRequest(BaseModel):
    full_name: str | None = None
    password: str | None = None


@router.post("/login")
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == payload.email.strip().lower()))
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")

    token = create_access_token(user)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {"id": user.id, "email": user.email, "full_name": user.full_name},
    }


@router.post("/logout")
def logout(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    user.token_version += 1
    db.commit()
    return {"status": "logged_out"}


@router.get("/me")
def me(user: User = Depends(get_current_user)):
    return {"id": user.id, "email": user.email, "full_name": user.full_name}


@router.get("/invitations/{raw_token}")
def inspect_invitation(raw_token: str, db: Session = Depends(get_db)):
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    invite = db.scalar(select(Invitation).where(Invitation.token_hash == token_hash))
    now = datetime.now(timezone.utc)
    if not invite or invite.used_at is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invitation is invalid or already used")
    expires_at = invite.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < now:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invitation has expired")

    case = db.get(Case, invite.case_id)
    existing_user = db.scalar(select(User).where(User.email == invite.email.strip().lower()))
    return {
        "email": invite.email,
        "role": invite.role,
        "case_id": invite.case_id,
        "case_title": case.title if case else "Case",
        "user_exists": existing_user is not None,
        "existing_name": existing_user.full_name if existing_user else None,
    }


@router.post("/invitations/{raw_token}/accept")
def accept_invitation(raw_token: str, payload: AcceptInviteRequest, db: Session = Depends(get_db)):
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    invite = db.scalar(select(Invitation).where(Invitation.token_hash == token_hash))
    now = datetime.now(timezone.utc)

    if not invite or invite.used_at is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invitation is invalid or already used")

    expires_at = invite.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < now:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invitation has expired")

    case = db.get(Case, invite.case_id)
    if not case:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Case not found")

    email = invite.email.strip().lower()
    user = db.scalar(select(User).where(User.email == email))
    if not user:
        if not payload.full_name or not payload.password:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Full name and password are required for a new user account",
            )
        user = User(
            email=email,
            full_name=payload.full_name.strip(),
            password_hash=hash_password(payload.password),
        )
        db.add(user)
        db.flush()

    firm_mem = db.scalar(
        select(FirmMembership).where(
            FirmMembership.firm_id == case.firm_id,
            FirmMembership.user_id == user.id,
        )
    )
    if not firm_mem:
        db.add(
            FirmMembership(
                firm_id=case.firm_id,
                user_id=user.id,
                is_external_invite=(invite.role == "reviewer"),
            )
        )

    case_mem = db.scalar(
        select(CaseMembership).where(
            CaseMembership.case_id == case.id,
            CaseMembership.user_id == user.id,
        )
    )
    if case_mem:
        case_mem.role = invite.role
        case_mem.revoked_at = None
        case_mem.access_version += 1
    else:
        db.add(CaseMembership(case_id=case.id, user_id=user.id, role=invite.role))

    invite.used_at = now
    log_audit(
        db,
        case_id=case.id,
        actor_user_id=user.id,
        action="invitation.accepted",
        resource_type="case_membership",
        resource_id=user.id,
        metadata={"role": invite.role},
    )
    db.commit()

    token = create_access_token(user)
    return {
        "access_token": token,
        "token_type": "bearer",
        "case_id": case.id,
        "role": invite.role,
        "user": {"id": user.id, "email": user.email, "full_name": user.full_name},
    }
