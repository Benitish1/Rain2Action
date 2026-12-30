"""Community impact reporting: public submission, photo evidence, verification and administrative review."""

from __future__ import annotations

import hashlib
import io
import secrets
import warnings
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, joinedload

from ..config import get_settings
from ..db import get_db
from ..models import CommunityReport, Dataset, GeographicArea, ImpactReport, Notification, ReportEvidence, User
from ..security import audit, can, get_current_user, rate_limit, require
from ..services.delivery import deliver_pending, notify
from ..services.ingestion import IMPACT_CATEGORIES, points_to_sectors
from .common import check_area_scope, district_of

router = APIRouter(tags=["community reports"])

SEVERITIES = ("low", "medium", "high")
MAX_FILES, MAX_FILE_BYTES, MAX_PIXELS = 3, 8 * 1024 * 1024, 40_000_000
MAX_AGE_DAYS = 30
TRANSITIONS = {
    "submitted": {"under_review", "verified", "rejected", "duplicate"},
    "under_review": {"verified", "rejected", "duplicate"},
    "verified": {"under_review"}, "rejected": {"under_review"}, "duplicate": {"under_review"},
}
PUBLIC_STATUS = {"submitted": "Received", "under_review": "Being reviewed", "verified": "Verified",
                 "rejected": "Closed: could not be confirmed", "duplicate": "Closed: already reported"}
DATASET = "Community impact reports (verified)"


def clean_image(raw: bytes) -> bytes:
    """Decode and re-encode a photo. This drops EXIF (including the phone's GPS position) and anything that
    is not image data, and rejects files that only pretend to be images."""
    from PIL import Image, ImageOps

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error")  # decompression-bomb warnings
            img = Image.open(io.BytesIO(raw), formats=["JPEG", "PNG", "WEBP"])
            if img.width * img.height > MAX_PIXELS:
                raise ValueError("too many pixels")
            img = ImageOps.exif_transpose(img).convert("RGB")
    except Exception:
        raise HTTPException(422, "A photo could not be read. Use a JPEG, PNG or WebP image.")
    img.thumbnail((1600, 1600))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=82)
    return out.getvalue()


def _submit(db: Session, *, user: User | None, area_id: int | None, latitude: float | None, longitude: float | None,
            event_time: datetime, impact_category: str, severity: str, description: str, reporter_name: str | None,
            reporter_contact: str | None, files: list[UploadFile]) -> CommunityReport:
    if impact_category not in IMPACT_CATEGORIES:
        raise HTTPException(422, "Unknown impact type")
    if severity not in SEVERITIES:
        raise HTTPException(422, "severity must be low, medium or high")
    description = description.strip()
    if not 10 <= len(description) <= 2000:
        raise HTTPException(422, "Describe what happened in 10 to 2000 characters")
    if event_time.tzinfo is None:
        event_time = event_time.replace(tzinfo=timezone(timedelta(hours=2)))  # Kigali time
    now = datetime.now(timezone.utc)
    if event_time > now + timedelta(minutes=10):
        raise HTTPException(422, "The event time is in the future")
    if event_time < now - timedelta(days=MAX_AGE_DAYS):
        raise HTTPException(422, f"Only events of the last {MAX_AGE_DAYS} days can be reported here")
    point = None
    if (latitude is None) != (longitude is None):
        raise HTTPException(422, "Give both latitude and longitude")
    if latitude is not None and longitude is not None:
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise HTTPException(422, "The coordinates are not valid")
        found = points_to_sectors(db, [longitude], [latitude])[0]
        if found is None:
            raise HTTPException(422, "The location is not inside Rwanda")
        area_id, point = found, f"SRID=4326;POINT({longitude} {latitude})"
    area = db.get(GeographicArea, area_id) if area_id else None
    if area is None or area.administrative_level != "sector":
        raise HTTPException(422, "Choose the sector where it happened, or share a location")
    if len(files) > MAX_FILES:
        raise HTTPException(422, f"At most {MAX_FILES} photos")

    r = CommunityReport(
        reference=f"R2A-{secrets.token_hex(4).upper()}", area_id=area.area_id, location=point, event_time=event_time,
        impact_category=impact_category, severity=severity, description=description, submitted_by=user.user_id if user else None,
        reporter_name=(reporter_name or "").strip()[:120] or None, reporter_contact=(reporter_contact or "").strip()[:120] or None)
    for f in files:
        raw = f.file.read(MAX_FILE_BYTES + 1)
        if len(raw) > MAX_FILE_BYTES:
            raise HTTPException(413, "Each photo can be at most 8 MB")
        img = clean_image(raw)
        r.evidence.append(ReportEvidence(content_type="image/jpeg", size_bytes=len(img), sha256=hashlib.sha256(img).hexdigest(),
                                         content=img))
    db.add(r)
    db.flush()
    for u in db.scalars(select(User).where(User.account_status == "active", User.role.in_(["disaster_officer", "district_authority"]))):
        if u.role == "disaster_officer" or u.area_id == area.parent_area_id:
            notify(db, Notification(
                user_id=u.user_id, title=f"New community report: {impact_category.replace('_', ' ')} in {area.area_name}",
                notification_message=f"Report {r.reference} ({severity} severity) needs verification.",
                priority="high" if severity == "high" else "normal"))
    audit(db, user, "report_submitted", "community_report", r.report_id, {"reference": r.reference, "photos": len(files)})
    db.commit()
    return r


# --------------------------------------------------------------------------------- public


def public_enabled() -> None:
    if not get_settings().public_reporting:
        raise HTTPException(404, "Public reporting is switched off")


@router.get("/public/areas", dependencies=[Depends(public_enabled)])
def public_areas(db: Session = Depends(get_db)):
    """District and sector names for the public form."""
    out: dict[str, list] = {}
    for d, i, s in db.execute(text(
            "SELECT d.area_name, s.area_id, s.area_name FROM geographic_areas s JOIN geographic_areas d ON d.area_id = s.parent_area_id "
            "WHERE s.administrative_level='sector' ORDER BY 1, 3")):
        out.setdefault(d, []).append({"area_id": i, "area_name": s})
    return [{"district": d, "sectors": s} for d, s in out.items()]


@router.post("/public/reports", status_code=201, dependencies=[Depends(public_enabled)])
def public_submit(request: Request, tasks: BackgroundTasks, event_time: datetime = Form(...), impact_category: str = Form(...),
                  severity: str = Form("medium"), description: str = Form(...), area_id: int | None = Form(None),
                  latitude: float | None = Form(None), longitude: float | None = Form(None), reporter_name: str | None = Form(None),
                  reporter_contact: str | None = Form(None), website: str = Form(""), files: list[UploadFile] = File([]),
                  db: Session = Depends(get_db)):
    if website:  # hidden field that only bots fill in
        raise HTTPException(422, "The report could not be accepted")
    rate_limit(f"report:{request.client.host if request.client else '?'}", limit=5, seconds=3600)
    rate_limit("report:all", limit=200, seconds=3600)  # client addresses can be spoofed behind proxies
    r = _submit(db, user=None, area_id=area_id, latitude=latitude, longitude=longitude, event_time=event_time,
                impact_category=impact_category, severity=severity, description=description, reporter_name=reporter_name,
                reporter_contact=reporter_contact, files=files)
    tasks.add_task(deliver_pending)
    return {"reference": r.reference, "status": PUBLIC_STATUS[r.status]}


@router.get("/public/reports/{reference}", dependencies=[Depends(public_enabled)])
def public_status(reference: str, request: Request, db: Session = Depends(get_db)):
    """Status only: no description, photos or reporter details."""
    rate_limit(f"lookup:{request.client.host if request.client else '?'}", limit=30, seconds=600)
    r = db.scalar(select(CommunityReport).where(CommunityReport.reference == reference.strip().upper()))
    if r is None:
        raise HTTPException(404, "No report with this reference")
    return {"reference": r.reference, "status": PUBLIC_STATUS[r.status], "submitted_at": r.created_at, "reviewed_at": r.reviewed_at}


# ----------------------------------------------------------------------------- signed in


@router.post("/reports", status_code=201)
def submit(tasks: BackgroundTasks, event_time: datetime = Form(...), impact_category: str = Form(...), severity: str = Form("medium"),
           description: str = Form(...), area_id: int | None = Form(None), latitude: float | None = Form(None),
           longitude: float | None = Form(None), files: list[UploadFile] = File([]), db: Session = Depends(get_db),
           user: User = Depends(get_current_user)):
    rate_limit(f"report:user:{user.user_id}", limit=30, seconds=3600)
    r = _submit(db, user=user, area_id=area_id, latitude=latitude, longitude=longitude, event_time=event_time,
                impact_category=impact_category, severity=severity, description=description, reporter_name=user.full_name,
                reporter_contact=user.email, files=files)
    tasks.add_task(deliver_pending)
    return {"report_id": r.report_id, "reference": r.reference, "status": r.status}


def _out(r: CommunityReport, user: User) -> dict:
    out = {"report_id": r.report_id, "reference": r.reference, "area_id": r.area_id, "area_name": r.area.area_name,
           "district": r.area.parent.area_name, "event_time": r.event_time, "impact_category": r.impact_category,
           "severity": r.severity, "description": r.description, "status": r.status, "photos": len(r.evidence),
           "source": "Staff" if r.submitted_by else "Public", "created_at": r.created_at,
           "reviewed_by": r.reviewer.full_name if r.reviewer else None, "reviewed_at": r.reviewed_at,
           "review_note": r.review_note, "impact_report_id": r.impact_report_id}
    if can(user, "review_reports"):  # personal data: reviewers only
        out |= {"reporter_name": r.reporter_name, "reporter_contact": r.reporter_contact}
    return out


@router.get("/reports")
def list_reports(status: str | None = None, limit: int = 200, db: Session = Depends(get_db),
                 user: User = Depends(require("view_reports"))):
    scope = [CommunityReport.area.has(GeographicArea.parent_area_id == user.area_id)] if user.role == "district_authority" else []
    counts = dict(db.execute(select(CommunityReport.status, func.count()).where(*scope).group_by(CommunityReport.status)).all())
    q = select(CommunityReport).where(*scope).options(
        joinedload(CommunityReport.area).joinedload(GeographicArea.parent), joinedload(CommunityReport.reviewer),
        joinedload(CommunityReport.evidence)).order_by(CommunityReport.created_at.desc()).limit(min(max(limit, 1), 500))
    if status:
        q = q.where(CommunityReport.status == status)
    return {"counts": counts, "items": [_out(r, user) for r in db.scalars(q).unique()]}


def _get(db: Session, report_id: int, user: User) -> CommunityReport:
    r = db.get(CommunityReport, report_id)
    if r is None:
        raise HTTPException(404, "Report not found")
    check_area_scope(db, user, r.area_id)
    return r


def _context(db: Session, r: CommunityReport) -> dict:
    """Independent evidence that helps a reviewer judge the report."""
    day = r.event_time.astimezone(timezone(timedelta(hours=2))).date()
    rain = [dict(x) for x in db.execute(text(
        "SELECT product, date, rainfall_mm, stage FROM rainfall_products WHERE area_id = :a AND date BETWEEN :s AND :e ORDER BY date, product"
    ), {"a": r.area_id, "s": day - timedelta(days=4), "e": day}).mappings()]
    nearby = [dict(x) for x in db.execute(text(
        "SELECT c.report_id, c.reference, c.impact_category, c.status, c.event_time, a.area_name FROM community_reports c "
        "JOIN geographic_areas a ON a.area_id = c.area_id WHERE c.report_id <> :id AND a.parent_area_id = :d "
        "AND c.event_time BETWEEN CAST(:t AS timestamptz) - interval '48 hours' AND CAST(:t AS timestamptz) + interval '48 hours' "
        "ORDER BY (c.area_id = :a) DESC, c.event_time LIMIT 10"
    ), {"id": r.report_id, "a": r.area_id, "d": district_of(db, r.area_id), "t": r.event_time}).mappings()]
    same = db.scalars(text(
        "SELECT DISTINCT c.reference FROM report_evidence e JOIN report_evidence o ON o.sha256 = e.sha256 AND o.report_id <> e.report_id "
        "JOIN community_reports c ON c.report_id = o.report_id WHERE e.report_id = :id"), {"id": r.report_id}).all()
    return {"real_rainfall": rain, "nearby_reports": nearby, "same_photo_in": list(same)}


@router.get("/reports/{report_id}")
def report_detail(report_id: int, db: Session = Depends(get_db), user: User = Depends(require("view_reports"))):
    r = _get(db, report_id, user)
    pos = db.execute(text("SELECT ST_Y(location) AS lat, ST_X(location) AS lon FROM community_reports WHERE report_id = :i"),
                     {"i": report_id}).mappings().one()
    return {**_out(r, user), "location": dict(pos) if pos["lat"] is not None else None,
            "evidence": [{"evidence_id": e.evidence_id, "size_bytes": e.size_bytes} for e in r.evidence],
            "context": _context(db, r), "next_statuses": sorted(TRANSITIONS[r.status])}


@router.get("/reports/{report_id}/evidence/{evidence_id}")
def evidence(report_id: int, evidence_id: int, db: Session = Depends(get_db), user: User = Depends(require("view_reports"))):
    _get(db, report_id, user)
    e = db.get(ReportEvidence, evidence_id)
    if e is None or e.report_id != report_id:
        raise HTTPException(404, "Photo not found")
    return Response(e.content, media_type=e.content_type, headers={"Cache-Control": "private, no-store"})


class ReviewIn(BaseModel):
    status: str
    note: str | None = Field(default=None, max_length=2000)


def _publish(db: Session, r: CommunityReport) -> ImpactReport:
    """A verified report becomes an impact record, which is what history and model training read."""
    demo = get_settings().demo_mode
    ds = db.scalar(select(Dataset).where(Dataset.name == DATASET))
    if ds is None:
        ds = Dataset(name=DATASET, category="impacts", data_kind="reported", source="Rain2Action community reports",
                     license="Internal", spatial_coverage="Rwanda", description="Reports verified by authorised reviewers.",
                     suitable_for_training=True)
        db.add(ds)
        db.flush()
    rec = ImpactReport(
        area_id=r.area_id, event_time=r.event_time, impact_category=r.impact_category, description=r.description, severity=r.severity,
        # entries made while trying out the demonstration must never count as real events
        verification_status="simulated" if demo else "verified", data_kind="simulated" if demo else "reported",
        data_source=f"Community report {r.reference}", location=r.location, dataset_id=ds.dataset_id)
    db.add(rec)
    db.flush()
    return rec


@router.patch("/reports/{report_id}")
def review(report_id: int, body: ReviewIn, db: Session = Depends(get_db), user: User = Depends(require("review_reports"))):
    r = _get(db, report_id, user)
    db.refresh(r, with_for_update=True)  # two reviewers cannot both publish the same report
    if body.status not in TRANSITIONS[r.status]:
        raise HTTPException(409, f"A report that is {r.status.replace('_', ' ')} cannot become {body.status.replace('_', ' ')}")
    note = (body.note or "").strip() or None
    if (body.status in ("rejected", "duplicate") or r.status == "verified") and not note:
        raise HTTPException(422, "Please give a reason")
    if body.status == "verified" and r.submitted_by == user.user_id:
        raise HTTPException(403, "Somebody else must verify a report you submitted")
    before = r.status
    if body.status == "verified":
        r.impact_report_id = _publish(db, r).report_id
    elif r.impact_report_id:  # verification withdrawn: take the impact record back
        rec = db.get(ImpactReport, r.impact_report_id)
        r.impact_report_id = None
        db.flush()
        if rec:
            db.delete(rec)
    r.status, r.reviewed_by, r.reviewed_at = body.status, user.user_id, datetime.now(timezone.utc)
    r.review_note = note or r.review_note
    audit(db, user, "report_reviewed", "community_report", r.report_id, {"before": before, "after": r.status, "note": note})
    db.commit()
    db.refresh(r)
    return _out(r, user)
