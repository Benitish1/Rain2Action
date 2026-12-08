from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import RainfallThreshold, User
from ..security import audit, can, get_current_user, require
from ..services import rainfall as rf
from .common import area_or_404, sector_ids_for

router = APIRouter(prefix="/rainfall", tags=["rainfall analysis"])


def _today() -> date:
    s = get_settings()
    return date.fromisoformat(s.reference_date) if s.demo_mode else datetime.now(timezone.utc).date()


def _national_ids(db: Session) -> list[int]:
    from sqlalchemy import text

    return [r[0] for r in db.execute(text("SELECT area_id FROM geographic_areas WHERE administrative_level='sector'"))]


@router.get("/series")
def series(area_id: int | None = None, start: date | None = None, end: date | None = None,
           db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """Daily areal rainfall (observed or simulated) and 72 h forecasts for an area, or nationally."""
    end = end or _today()
    start = start or end - timedelta(days=89)
    ids = sector_ids_for(db, area_id) if area_id else _national_ids(db)
    if not ids:
        raise HTTPException(404, "Area not found")
    s = rf.area_series(db, ids, start, end)
    f = rf.forecast_series(db, ids, start, end)
    return {
        "area_id": area_id, "start": start, "end": end,
        "observed": [{"date": d.date(), "rainfall_mm": None if r != r else round(r, 1), "coverage": round(c or 0, 3), "data_kind": k}
                     for d, r, c, k in zip(s.date, s.rainfall_mm, s.coverage, s.data_kind)],
        "forecast_72h": [{"issue_date": d, "rainfall_mm": round(v, 1) if v == v else None, "data_kind": k}
                         for d, v, k in zip(f.issue_date, f.forecast_72h_mm, f.data_kind)],
    }


@router.get("/accumulation")
def accumulation(area_id: int, end: date | None = None, days: int = Query(7, ge=1, le=365),
                 db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """Rainfall accumulation over a configurable period (FR-015)."""
    area_or_404(db, area_id)
    end = end or _today()
    s = rf.area_series(db, sector_ids_for(db, area_id), end - timedelta(days=days + 1), end)
    return rf.accumulation(s, end, days)


@router.get("/anomaly")
def anomaly(area_id: int, end: date | None = None, days: int = Query(30, ge=1, le=365),
            db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """Compare an accumulation with the same calendar window in previous years (FR-016, FR-017)."""
    area_or_404(db, area_id)
    end = end or _today()
    s = rf.area_series(db, sector_ids_for(db, area_id), None, end)
    acc = rf.accumulation(s, end, days)
    return {"accumulation": acc, "historical_comparison": rf.historical_comparison(s, end, days)}


# ------------------------------------------------------------------ thresholds (FR-018)


class ThresholdIn(BaseModel):
    name: str = Field(min_length=3)
    accumulation_hours: int = Field(ge=1, le=720)
    threshold_mm: float = Field(gt=0, lt=2000)
    level: str = "advisory"
    notes: str | None = None


class ThresholdPatch(BaseModel):
    name: str | None = None
    threshold_mm: float | None = Field(default=None, gt=0, lt=2000)
    level: str | None = None
    notes: str | None = None
    approval_status: str | None = None  # placeholder | approved | retired


def t_out(t: RainfallThreshold) -> dict:
    return {"threshold_id": t.threshold_id, "name": t.name, "accumulation_hours": t.accumulation_hours,
            "threshold_mm": t.threshold_mm, "level": t.level, "approval_status": t.approval_status,
            "approved_by": t.approved_by, "approved_at": t.approved_at, "notes": t.notes}


@router.get("/thresholds")
def thresholds(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return [t_out(t) for t in db.scalars(select(RainfallThreshold).order_by(RainfallThreshold.accumulation_hours,
                                                                            RainfallThreshold.threshold_mm))]


@router.post("/thresholds", status_code=201)
def create_threshold(body: ThresholdIn, db: Session = Depends(get_db), user: User = Depends(require("manage_thresholds"))):
    t = RainfallThreshold(**body.model_dump(), approval_status="placeholder")
    db.add(t)
    db.flush()
    audit(db, user, "threshold_created", "rainfall_threshold", t.threshold_id, body.model_dump())
    db.commit()
    return t_out(t)


@router.patch("/thresholds/{threshold_id}")
def update_threshold(threshold_id: int, body: ThresholdPatch, db: Session = Depends(get_db),
                     user: User = Depends(require("manage_thresholds"))):
    t = db.get(RainfallThreshold, threshold_id)
    if t is None:
        raise HTTPException(404, "Threshold not found")
    ch = body.model_dump(exclude_unset=True)
    status = ch.pop("approval_status", None)
    if ch and t.approval_status == "approved":
        t.approval_status, t.approved_by, t.approved_at = "placeholder", None, None  # changed values need re-approval
    for k, v in ch.items():
        setattr(t, k, v)
    if status:
        if status not in ("placeholder", "approved", "retired"):
            raise HTTPException(422, "approval_status must be placeholder, approved or retired")
        if status == "approved":
            if not can(user, "approve_thresholds"):
                raise HTTPException(403, "Only meteorologists can approve rainfall thresholds")
            t.approved_by, t.approved_at = user.user_id, datetime.now(timezone.utc)
        t.approval_status = status
    audit(db, user, "threshold_updated", "rainfall_threshold", t.threshold_id, body.model_dump(exclude_unset=True))
    db.commit()
    return t_out(t)
