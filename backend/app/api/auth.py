from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..security import PERMISSIONS, ROLES, audit, create_access_token, get_current_user, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginIn(BaseModel):
    email: str
    password: str


def user_out(u: User) -> dict:
    return {
        "user_id": u.user_id, "full_name": u.full_name, "email": u.email, "role": u.role,
        "role_label": ROLES.get(u.role, u.role), "account_status": u.account_status,
        "area_id": u.area_id, "area_name": u.area.area_name if u.area else None,
        "organization": u.organization,
        "created_at": u.created_at, "last_login_at": u.last_login_at,
        "permissions": sorted(k for k, roles in PERMISSIONS.items() if u.role in roles),
    }


def _login(db: Session, email: str, password: str) -> dict:
    u = db.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))
    if u is None or not verify_password(password, u.password_hash):
        audit(db, None, "login_failed", "user", details={"email": email})
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Incorrect email or password")
    if u.account_status != "active":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This account is deactivated")
    u.last_login_at = datetime.now(timezone.utc)
    audit(db, u, "login", "user", u.user_id)
    db.commit()
    return {"access_token": create_access_token(u), "token_type": "bearer", "user": user_out(u)}


@router.post("/login")
def login(body: LoginIn, db: Session = Depends(get_db)):
    return _login(db, body.email, body.password)


@router.post("/token", include_in_schema=False)
def token(form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    """OAuth2 password flow, used by the Swagger UI 'Authorize' button."""
    return _login(db, form.username, form.password)


@router.get("/me")
def me(user: User = Depends(get_current_user)):
    return user_out(user)
