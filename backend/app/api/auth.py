from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import User
from ..security import PERMISSIONS, ROLES, audit, create_access_token, get_current_user, hash_password, verify_password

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


def _throttle(db: Session, email: str, ip: str) -> None:
    """Slow down password guessing. The tight limit is per account *and* address, so an attacker cannot lock an
    officer out from elsewhere; the wide limit per account covers forged addresses."""
    s = get_settings()
    same_ip, total = db.execute(text(
        "SELECT count(*) FILTER (WHERE details->>'ip' = :ip), count(*) FROM audit_logs WHERE action = 'login_failed' "
        "AND created_at > :since AND lower(details->>'email') = :e"
    ), {"ip": ip, "e": email.strip().lower(), "since": datetime.now(timezone.utc) - timedelta(minutes=s.login_window_minutes)}).one()
    if same_ip >= s.login_max_failures or total >= s.login_max_failures * 6:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            f"Too many failed sign-ins. Try again in {s.login_window_minutes} minutes.")


# Compared against when the account does not exist, so response time does not reveal which emails are registered.
_DUMMY_HASH = hash_password("no such account")


def _login(db: Session, email: str, password: str, request: Request) -> dict:
    ip = request.client.host if request.client else "unknown"
    _throttle(db, email, ip)
    u = db.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))
    ok = verify_password(password, u.password_hash if u else _DUMMY_HASH)
    if u is None or not ok:
        audit(db, None, "login_failed", "user", details={"email": email[:254], "ip": ip})
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Incorrect email or password")
    if u.account_status != "active":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This account is deactivated")
    u.last_login_at = datetime.now(timezone.utc)
    audit(db, u, "login", "user", u.user_id)
    db.commit()
    return {"access_token": create_access_token(u), "token_type": "bearer", "user": user_out(u)}


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    return _login(db, body.email, body.password, request)


@router.post("/token", include_in_schema=False)
def token(request: Request, form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    """OAuth2 password flow, used by the Swagger UI 'Authorize' button."""
    return _login(db, form.username, form.password, request)


@router.get("/me")
def me(user: User = Depends(get_current_user)):
    return user_out(user)
