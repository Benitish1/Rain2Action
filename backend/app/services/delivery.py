"""External notification delivery: email and SMS with an outbox, retries and delivery tracking.

A message is queued in the same transaction as its in-app notification, so nothing is lost when a provider is
down. Users opt in per channel. With the default ``dry_run`` providers nobody is contacted: the platform
records exactly what it would have sent.
"""

from __future__ import annotations

import logging
import smtplib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Notification, NotificationDelivery, NotificationPreference

log = logging.getLogger("rain2action.delivery")

RANK = {"normal": 0, "high": 1, "urgent": 2}
MAX_ATTEMPTS = 4
BACKOFF_MINUTES = [1, 5, 30]
CLAIM_MINUTES = 10
FOOTER = "Decision support for authorised staff. Not an official warning."


class SendError(Exception):
    def __init__(self, message: str, permanent: bool = False):
        super().__init__(message)
        self.permanent = permanent


@dataclass
class Sent:
    provider: str
    message_id: str | None = None
    dry_run: bool = False


def notify(db: Session, n: Notification) -> Notification:
    """Add an in-app notification and queue the user's external channels in the same transaction."""
    db.add(n)
    db.flush()
    for p in db.scalars(select(NotificationPreference).where(NotificationPreference.user_id == n.user_id,
                                                             NotificationPreference.enabled.is_(True))):
        if RANK.get(n.priority, 0) >= RANK.get(p.min_priority, 1):
            db.add(NotificationDelivery(notification_id=n.notification_id, channel=p.channel, destination=p.destination))
    db.flush()
    return n


# ------------------------------------------------------------------------------- content


def demo_label() -> str:
    return "[DEMO, simulated data] " if get_settings().demo_mode else ""


def email_content(n: Notification) -> tuple[str, str]:
    link = f"{get_settings().app_url.rstrip('/')}/notifications"
    return f"{demo_label()}Rain2Action: {n.title}", f"{n.notification_message}\n\nOpen Rain2Action: {link}\n\n{FOOTER}\n"


def sms_content(n: Notification) -> str:
    """At most two SMS segments (306 GSM characters). The caveat is never the part that gets cut."""
    head, tail = f"{demo_label()}Rain2Action: ", " Not an official warning."
    body = n.title.replace("–", "-")
    room = 306 - len(head) - len(tail)
    return head + (body if len(body) <= room else body[: room - 3] + "...") + tail


# ----------------------------------------------------------------------------- providers


def send_email(to: str, subject: str, body: str) -> Sent:
    s = get_settings()
    if s.email_provider == "dry_run":
        return Sent("dry_run", dry_run=True)
    if s.email_provider != "smtp" or not (s.smtp_host and s.smtp_from):
        raise SendError("Email is not configured correctly (R2A_EMAIL_PROVIDER, R2A_SMTP_HOST, R2A_SMTP_FROM)", permanent=True)
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = " ".join(subject.split()), s.smtp_from, to
    msg.set_content(body)
    try:
        cls = smtplib.SMTP_SSL if s.smtp_port == 465 else smtplib.SMTP
        with cls(s.smtp_host, s.smtp_port, timeout=20) as c:
            if s.smtp_port != 465 and s.smtp_user:
                c.starttls()  # credentials are never sent in the clear
            if s.smtp_user:
                c.login(s.smtp_user, s.smtp_password or "")
            c.send_message(msg)
    except (smtplib.SMTPRecipientsRefused, smtplib.SMTPAuthenticationError) as e:
        raise SendError(type(e).__name__, permanent=True)
    except (smtplib.SMTPException, OSError) as e:
        raise SendError(f"{type(e).__name__}: {e}"[:300])
    return Sent("smtp")


def send_sms(to: str, body: str) -> Sent:
    import requests

    s = get_settings()
    if s.sms_provider == "dry_run":
        return Sent("dry_run", dry_run=True)
    if s.sms_provider not in ("africastalking", "twilio") or not (s.sms_username and s.sms_api_key):
        raise SendError("SMS is not configured correctly (R2A_SMS_PROVIDER, R2A_SMS_USERNAME, R2A_SMS_API_KEY)", permanent=True)
    try:
        if s.sms_provider == "africastalking":
            host = "api.sandbox.africastalking.com" if s.sms_username == "sandbox" else "api.africastalking.com"
            data = {"username": s.sms_username, "to": to, "message": body, "bulkSMSMode": 1}
            if s.sms_sender:
                data["from"] = s.sms_sender
            r = requests.post(f"https://{host}/version1/messaging", data=data, timeout=20,
                              headers={"apiKey": s.sms_api_key, "Accept": "application/json"})
        else:
            data = {"To": to, "Body": body, "From": s.sms_sender or ""}
            if s.webhook_token:
                data["StatusCallback"] = f"{s.app_url.rstrip('/')}/api/webhooks/sms/{s.webhook_token}"
            r = requests.post(f"https://api.twilio.com/2010-04-01/Accounts/{s.sms_username}/Messages.json", data=data,
                              auth=(s.sms_username, s.sms_api_key), timeout=20)
    except requests.RequestException as e:
        raise SendError(type(e).__name__)
    if r.status_code >= 400:
        raise SendError(f"{s.sms_provider} answered HTTP {r.status_code}",
                        permanent=r.status_code < 500 and r.status_code not in (408, 429))
    try:
        if s.sms_provider == "twilio":
            return Sent("twilio", r.json().get("sid"))
        payload = r.json()["SMSMessageData"]
        if not payload.get("Recipients"):
            raise SendError(str(payload.get("Message", "No recipient accepted"))[:200], permanent=True)
        rec = payload["Recipients"][0]
    except (ValueError, KeyError, TypeError):
        # accepted with HTTP 2xx but unreadable: retrying could send the same SMS twice
        raise SendError(f"{s.sms_provider} sent an unexpected answer", permanent=True)
    if int(rec.get("statusCode", 0)) not in (100, 101, 102):
        raise SendError(f"Rejected: {rec.get('status')}", permanent=int(rec.get("statusCode", 0)) < 500)
    return Sent("africastalking", rec.get("messageId"))


# -------------------------------------------------------------------------------- outbox


def attempt(db: Session, d: NotificationDelivery) -> None:
    now = datetime.now(timezone.utc)
    d.attempts += 1
    try:
        res = send_email(d.destination, *email_content(d.notification)) if d.channel == "email" \
            else send_sms(d.destination, sms_content(d.notification))
        d.provider, d.provider_message_id, d.error, d.sent_at = res.provider, res.message_id, None, now
        d.status = "dry_run" if res.dry_run else "sent"
    except SendError as e:
        d.error = str(e)
        if e.permanent or d.attempts >= MAX_ATTEMPTS:
            d.status = "failed"
        else:
            d.status = "queued"
            d.next_attempt_at = now + timedelta(minutes=BACKOFF_MINUTES[d.attempts - 1])


def process_due(db: Session, limit: int = 100) -> int:
    """Send everything that is due. Rows are claimed one by one, so parallel workers never share a message.
    A claim expires after a few minutes, which recovers messages whose worker died while sending."""
    n = 0
    while n < limit:
        now = datetime.now(timezone.utc)
        d = db.scalar(select(NotificationDelivery).where(
            NotificationDelivery.status.in_(["queued", "sending"]), NotificationDelivery.next_attempt_at <= now)
            .order_by(NotificationDelivery.delivery_id).limit(1).with_for_update(skip_locked=True))
        if d is None:
            db.rollback()
            break
        d.status, d.next_attempt_at = "sending", now + timedelta(minutes=CLAIM_MINUTES)
        db.commit()
        attempt(db, d)
        db.commit()
        n += 1
    return n


def deliver_pending() -> None:
    """Background-task entry point with its own session."""
    from ..db import SessionLocal

    db = SessionLocal()
    try:
        process_due(db)
    except Exception:
        log.exception("Notification delivery failed")
    finally:
        db.close()


REPORT_STATUS = {"success": "delivered", "delivered": "delivered", "failed": "failed", "rejected": "failed", "undelivered": "failed",
                 "absentsubscriber": "failed", "expired": "failed"}


def record_report(db: Session, message_id: str, status: str, reason: str | None) -> bool:
    """Apply a provider's delivery report. Late or repeated reports never undo a confirmed delivery."""
    d = db.scalar(select(NotificationDelivery).where(NotificationDelivery.provider_message_id == message_id))
    new = REPORT_STATUS.get(status.lower())
    if d is None or new is None or d.status == "delivered":
        return False
    d.status = new
    if new == "delivered":
        d.delivered_at, d.error = datetime.now(timezone.utc), None
    else:
        d.error = (reason or status)[:300]
    db.commit()
    return True
