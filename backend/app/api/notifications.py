from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Notification, User
from ..security import get_current_user

router = APIRouter(prefix="/notifications", tags=["notifications"])


def n_out(n: Notification) -> dict:
    return {"notification_id": n.notification_id, "title": n.title, "message": n.notification_message,
            "priority": n.priority, "status": n.status, "assessment_id": n.assessment_id, "run_id": n.run_id,
            "created_at": n.created_at, "status_changed_at": n.status_changed_at}


@router.get("")
def mine(status: str | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    q = select(Notification).where(Notification.user_id == user.user_id).order_by(Notification.created_at.desc()).limit(100)
    if status:
        q = q.where(Notification.status == status)
    counts = dict(db.execute(select(Notification.status, func.count()).where(Notification.user_id == user.user_id)
                             .group_by(Notification.status)).all())
    return {"counts": counts, "items": [n_out(n) for n in db.scalars(q)]}


class StatusIn(BaseModel):
    status: str = Field(pattern="^(pending|reviewed|resolved)$")


@router.patch("/{notification_id}")
def set_status(notification_id: int, body: StatusIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    n = db.get(Notification, notification_id)
    if n is None or n.user_id != user.user_id:
        raise HTTPException(404, "Notification not found")
    n.status, n.status_changed_at = body.status, datetime.now(timezone.utc)
    db.commit()
    return n_out(n)
