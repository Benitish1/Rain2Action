from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import AuditLog, GeographicArea, User
from ..security import ROLES, audit, hash_password, require
from .auth import user_out

router = APIRouter(tags=["users"])


class UserCreate(BaseModel):
    full_name: str = Field(min_length=2, max_length=200)
    email: EmailStr
    password: str = Field(min_length=10)
    role: str
    area_id: int | None = None
    organization: str | None = None


class UserUpdate(BaseModel):
    full_name: str | None = None
    role: str | None = None
    account_status: str | None = None
    area_id: int | None = None
    organization: str | None = None
    password: str | None = Field(default=None, min_length=10)


def _check(db: Session, role: str | None, area_id: int | None):
    if role is not None and role not in ROLES:
        raise HTTPException(422, f"Unknown role. Use one of: {', '.join(ROLES)}")
    if area_id is not None:
        a = db.get(GeographicArea, area_id)
        if a is None or a.administrative_level != "district":
            raise HTTPException(422, "area_id must be a district")


@router.get("/users/roles")
def roles(_: User = Depends(require("manage_users"))):
    return [{"role": k, "label": v} for k, v in ROLES.items()]


@router.get("/users")
def list_users(db: Session = Depends(get_db), _: User = Depends(require("manage_users"))):
    return [user_out(u) for u in db.scalars(select(User).order_by(User.user_id))]


@router.post("/users", status_code=201)
def create_user(body: UserCreate, db: Session = Depends(get_db), admin: User = Depends(require("manage_users"))):
    _check(db, body.role, body.area_id)
    if body.role == "district_authority" and body.area_id is None:
        raise HTTPException(422, "District authority accounts need a district (area_id)")
    if db.scalar(select(User).where(func.lower(User.email) == body.email.lower())):
        raise HTTPException(409, "A user with this email already exists")
    u = User(full_name=body.full_name, email=body.email.lower(), password_hash=hash_password(body.password),
             role=body.role, account_status="active", area_id=body.area_id, organization=body.organization)
    db.add(u)
    db.flush()
    audit(db, admin, "user_created", "user", u.user_id, {"email": u.email, "role": u.role})
    db.commit()
    return user_out(u)


@router.patch("/users/{user_id}")
def update_user(user_id: int, body: UserUpdate, db: Session = Depends(get_db), admin: User = Depends(require("manage_users"))):
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(404, "User not found")
    _check(db, body.role, body.area_id)
    changes = body.model_dump(exclude_unset=True)
    if "account_status" in changes and changes["account_status"] not in ("active", "inactive"):
        raise HTTPException(422, "account_status must be active or inactive")
    if u.user_id == admin.user_id and (changes.get("account_status") == "inactive" or changes.get("role", "admin") != "admin"):
        raise HTTPException(422, "You cannot deactivate or demote your own account")
    if "password" in changes:
        u.password_hash = hash_password(changes.pop("password"))
        u.password_changed_at = datetime.now(timezone.utc)
        changes["password"] = "(changed)"
    for k, v in changes.items():
        if k != "password":
            setattr(u, k, v)
    audit(db, admin, "user_updated", "user", u.user_id, changes)
    db.commit()
    return user_out(u)


@router.get("/audit-logs")
def audit_logs(limit: int = 200, db: Session = Depends(get_db), _: User = Depends(require("view_audit"))):
    rows = db.execute(
        select(AuditLog, User.email).outerjoin(User, User.user_id == AuditLog.user_id)
        .order_by(AuditLog.created_at.desc()).limit(min(limit, 1000))
    ).all()
    return [{"log_id": a.log_id, "user": email, "action": a.action, "entity": a.entity, "entity_id": a.entity_id,
             "details": a.details, "created_at": a.created_at} for a, email in rows]
