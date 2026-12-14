from __future__ import annotations

from fastapi import Depends, Header
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.security import decode_access_token
from app.db.models import User
from app.db.session import get_db


class Unauthorized(AppError):
    status_code = 401
    code = "unauthorized"


def current_user(authorization: str | None = Header(default=None), db: Session = Depends(get_db)) -> User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise Unauthorized("Authentication required")
    uid = decode_access_token(authorization.split(" ", 1)[1].strip())
    if uid is None:
        raise Unauthorized("Invalid or expired token")
    user = db.get(User, uid)
    if user is None:
        raise Unauthorized("User no longer exists")
    return user
