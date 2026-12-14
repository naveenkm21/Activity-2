from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Unauthorized, current_user
from app.core.errors import Conflict, ValidationFailed
from app.core.security import create_access_token, hash_password, verify_password
from app.db.models import AuditLog, Project, User
from app.db.session import get_db
from app.schemas.api import LoginIn, PasswordChangeIn, ProfileIn, RegisterIn, TokenOut, UserOut
from app.services import pipelines as pipeline_svc

router = APIRouter(prefix="/api/auth", tags=["auth"])
log = logging.getLogger(__name__)


def user_out(u: User) -> UserOut:
    return UserOut(id=str(u.id), email=u.email, full_name=u.full_name, created_at=u.created_at.isoformat(),
                   preferences=u.preferences or {})


@router.post("/register", response_model=TokenOut, status_code=201)
def register(body: RegisterIn, db: Session = Depends(get_db)):
    email = body.email.lower()
    if db.execute(select(User).where(User.email == email)).scalar_one_or_none():
        raise Conflict("An account with this email already exists")
    user = User(email=email, full_name=body.full_name.strip(), password_hash=hash_password(body.password), preferences={})
    db.add(user)
    db.flush()
    db.add(Project(owner_id=user.id, name="Default project", description="Created at registration"))
    db.flush()
    try:
        pipeline_svc.provision_demo(db, user)  # reproducible demonstration available immediately
    except Exception:  # noqa: BLE001 - registration must not fail because the demo could not be built
        log.exception("demo provisioning failed for %s", email)
    db.add(AuditLog(user_id=user.id, action="auth.register", target=email, detail={}))
    db.commit()
    token, exp = create_access_token(user.id)
    return TokenOut(access_token=token, expires_in=exp)


@router.post("/login", response_model=TokenOut)
def login(body: LoginIn, db: Session = Depends(get_db)):
    user = db.execute(select(User).where(User.email == body.email.lower())).scalar_one_or_none()
    if user is None or not verify_password(body.password, user.password_hash):
        raise Unauthorized("Incorrect email or password")
    db.add(AuditLog(user_id=user.id, action="auth.login", target=user.email, detail={}))
    db.commit()
    token, exp = create_access_token(user.id)
    return TokenOut(access_token=token, expires_in=exp)


@router.post("/logout", status_code=204)
def logout(user: User = Depends(current_user), db: Session = Depends(get_db)):
    # Tokens are stateless; the client discards it. Recorded for the audit trail.
    db.add(AuditLog(user_id=user.id, action="auth.logout", target=user.email, detail={}))
    db.commit()


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return user_out(user)


@router.put("/me", response_model=UserOut)
def update_me(body: ProfileIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    user = db.merge(user)
    user.full_name = body.full_name.strip()
    db.commit()
    return user_out(user)


@router.post("/change-password", status_code=204)
def change_password(body: PasswordChangeIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    user = db.merge(user)
    if not verify_password(body.current_password, user.password_hash):
        raise ValidationFailed("Current password is incorrect")
    user.password_hash = hash_password(body.new_password)
    db.add(AuditLog(user_id=user.id, action="auth.password_changed", target=user.email, detail={}))
    db.commit()
