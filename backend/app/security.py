"""Authentication (JWT bearer), password hashing (bcrypt) and role-based access control."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from .config import get_settings
from .db import get_db
from .models import AuditLog, User

ROLES = {
    "admin": "System Administrator",
    "meteorologist": "Meteorologist",
    "disaster_officer": "Disaster Management Officer",
    "district_authority": "District Authority",
    "researcher": "Researcher / Analyst",
    "viewer": "General Viewer",
}

# capability -> roles allowed
PERMISSIONS: dict[str, set[str]] = {
    "view_assessments": set(ROLES),
    "view_details": {"admin", "meteorologist", "disaster_officer", "district_authority", "researcher"},
    "run_assessment": {"admin", "meteorologist"},
    "review_recommendations": {"admin", "meteorologist", "disaster_officer"},
    "view_recommendations": {"admin", "meteorologist", "disaster_officer", "district_authority", "researcher"},
    "import_data": {"admin", "meteorologist"},
    "view_data_management": {"admin", "meteorologist", "researcher"},
    "manage_thresholds": {"admin", "meteorologist"},
    "approve_thresholds": {"meteorologist"},
    "view_models": {"admin", "meteorologist", "researcher"},
    "train_models": {"admin", "researcher"},
    "manage_users": {"admin"},
    "view_audit": {"admin"},
}

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/token")


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=12)).decode()


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), hashed.encode())
    except ValueError:
        return False


def create_access_token(user: User) -> str:
    s = get_settings()
    now = datetime.now(timezone.utc)
    payload = {"sub": str(user.user_id), "role": user.role, "iat": now, "exp": now + timedelta(minutes=s.access_token_minutes)}
    return jwt.encode(payload, s.jwt_secret, algorithm=s.jwt_algorithm)


def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> User:
    s = get_settings()
    cred_exc = HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired credentials",
                             headers={"WWW-Authenticate": "Bearer"})
    try:
        payload = jwt.decode(token, s.jwt_secret, algorithms=[s.jwt_algorithm])
        uid = int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise cred_exc
    user = db.get(User, uid)
    if user is None or user.account_status != "active":
        raise cred_exc
    return user


def can(user: User, capability: str) -> bool:
    return user.role in PERMISSIONS.get(capability, set())


def require(capability: str):
    def dep(user: User = Depends(get_current_user)) -> User:
        if not can(user, capability):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Your role ({ROLES.get(user.role, user.role)}) cannot do this.")
        return user

    return dep


def audit(db: Session, user: User | None, action: str, entity: str | None = None, entity_id=None, details: dict | None = None):
    db.add(AuditLog(user_id=user.user_id if user else None, action=action, entity=entity,
                    entity_id=None if entity_id is None else str(entity_id), details=details))
