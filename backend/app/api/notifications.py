import re
import secrets
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field, TypeAdapter, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import Notification, NotificationDelivery, NotificationPreference, User
from ..security import audit, get_current_user, rate_limit, require
from ..services import delivery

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


# -------------------------------------------------------------------- external channels (Phase 5)

CHANNELS = {"email", "sms"}


def d_out(d: NotificationDelivery) -> dict:
    return {"delivery_id": d.delivery_id, "notification_id": d.notification_id, "title": d.notification.title,
            "channel": d.channel, "destination": mask(d.destination), "provider": d.provider, "status": d.status,
            "attempts": d.attempts, "error": d.error, "created_at": d.created_at, "sent_at": d.sent_at,
            "delivered_at": d.delivered_at, "next_attempt_at": d.next_attempt_at if d.status == "queued" else None}


def mask(dest: str) -> str:
    if "@" in dest:
        name, host = dest.split("@", 1)
        return f"{name[:2]}***@{host}"
    return f"{dest[:4]}***{dest[-3:]}"


@router.get("/preferences")
def preferences(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    s = get_settings()
    rows = db.scalars(select(NotificationPreference).where(NotificationPreference.user_id == user.user_id))
    return {"providers": {"email": s.email_provider, "sms": s.sms_provider},
            "items": [{"channel": p.channel, "destination": p.destination, "enabled": p.enabled, "min_priority": p.min_priority} for p in rows]}


class PreferenceIn(BaseModel):
    destination: str = Field(min_length=5, max_length=254)
    enabled: bool = True
    min_priority: str = Field("high", pattern="^(normal|high|urgent)$")


@router.put("/preferences/{channel}")
def set_preference(channel: str, body: PreferenceIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if channel not in CHANNELS:
        raise HTTPException(404, "Channel must be email or sms")
    dest = body.destination.strip()
    if channel == "sms":
        dest = re.sub(r"[\s()-]", "", dest)
        if re.fullmatch(r"07\d{8}", dest):
            dest = "+25" + dest  # local Rwandan format
        if not re.fullmatch(r"\+[1-9]\d{7,14}", dest):
            raise HTTPException(422, "Use an international number such as +250 78x xxx xxx")
    else:
        try:
            dest = TypeAdapter(EmailStr).validate_python(dest)
        except ValidationError:
            raise HTTPException(422, "This email address is not valid")
    p = db.get(NotificationPreference, (user.user_id, channel)) or NotificationPreference(user_id=user.user_id, channel=channel)
    p.destination, p.enabled, p.min_priority = dest, body.enabled, body.min_priority
    db.add(p)
    audit(db, user, "notification_preference", "user", user.user_id,
          {"channel": channel, "enabled": p.enabled, "destination": mask(dest), "min_priority": p.min_priority})
    db.commit()
    return {"channel": channel, "destination": dest, "enabled": p.enabled, "min_priority": p.min_priority}


@router.post("/preferences/{channel}/test", status_code=202)
def send_test(channel: str, tasks: BackgroundTasks, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    p = db.get(NotificationPreference, (user.user_id, channel))
    if p is None or not p.enabled:
        raise HTTPException(409, "Save and enable this channel first")
    rate_limit(f"test:{user.user_id}", limit=3, seconds=600)
    n = Notification(user_id=user.user_id, title="Test message", priority="normal", status="resolved",
                     notification_message="This test confirms that your notification channel works.")
    db.add(n)
    db.flush()
    d = NotificationDelivery(notification_id=n.notification_id, channel=channel, destination=p.destination)
    db.add(d)
    db.commit()
    tasks.add_task(delivery.deliver_pending)
    return {"delivery_id": d.delivery_id}


@router.get("/deliveries")
def deliveries(all_users: bool = False, status: str | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Delivery history: your own messages, or everyone's for administrators."""
    if all_users:
        require("view_deliveries")(user)
    q = select(NotificationDelivery).join(Notification)
    c = select(NotificationDelivery.status, func.count()).join(Notification).group_by(NotificationDelivery.status)
    if not all_users:
        q, c = q.where(Notification.user_id == user.user_id), c.where(Notification.user_id == user.user_id)
    if status:
        q = q.where(NotificationDelivery.status == status)
    return {"counts": dict(db.execute(c).all()),
            "items": [d_out(d) for d in db.scalars(q.order_by(NotificationDelivery.delivery_id.desc()).limit(200))]}


@router.post("/deliveries/{delivery_id}/retry", status_code=202)
def retry(delivery_id: int, tasks: BackgroundTasks, db: Session = Depends(get_db), user: User = Depends(require("view_deliveries"))):
    d = db.get(NotificationDelivery, delivery_id)
    if d is None:
        raise HTTPException(404, "Delivery not found")
    if d.status != "failed":
        raise HTTPException(409, "Only failed messages can be sent again")
    d.status, d.attempts, d.next_attempt_at = "queued", 0, datetime.now(timezone.utc)
    audit(db, user, "delivery_retried", "notification_delivery", d.delivery_id)
    db.commit()
    tasks.add_task(delivery.deliver_pending)
    return d_out(d)


webhooks = APIRouter(prefix="/webhooks", tags=["notifications"])


@webhooks.post("/sms/{token}")
async def sms_report(token: str, request: Request, db: Session = Depends(get_db)):
    """Delivery reports from Africa's Talking (id, status, failureReason) or Twilio (MessageSid, MessageStatus)."""
    expected = get_settings().webhook_token
    if not expected or not secrets.compare_digest(token.encode(), expected.encode()):
        raise HTTPException(404, "Not found")
    f = await request.form()
    mid, status = f.get("id") or f.get("MessageSid"), f.get("status") or f.get("MessageStatus")
    if not mid or not status:
        raise HTTPException(422, "Missing message id or status")
    return {"updated": delivery.record_report(db, str(mid), str(status), str(f.get("failureReason") or f.get("ErrorCode") or "") or None)}
