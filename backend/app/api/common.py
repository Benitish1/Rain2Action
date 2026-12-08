from datetime import date, datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import AssessmentRun, GeographicArea, User

CATEGORY_RANK = {"Insufficient Data": -1, "Low": 0, "Moderate": 1, "High": 2, "Very High": 3}


def latest_run(db: Session, mode: str = "operational") -> AssessmentRun | None:
    return db.scalar(
        select(AssessmentRun).where(AssessmentRun.mode == mode, AssessmentRun.status == "completed")
        .order_by(AssessmentRun.issue_date.desc(), AssessmentRun.run_id.desc())
    )


def get_run(db: Session, run_id: int | None) -> AssessmentRun:
    run = db.get(AssessmentRun, run_id) if run_id else latest_run(db)
    if run is None:
        raise HTTPException(404, "No assessment run available yet")
    return run


def run_age(run: AssessmentRun) -> dict:
    """Age relative to the platform's 'today' (NFR-006/007)."""
    s = get_settings()
    today = date.fromisoformat(s.reference_date) if s.demo_mode else datetime.now(timezone.utc).date()
    issued = datetime.combine(run.issue_date, datetime.min.time()).replace(hour=18, tzinfo=timezone.utc)
    now = datetime.combine(today, datetime.min.time()).replace(hour=20, tzinfo=timezone.utc) if s.demo_mode \
        else datetime.now(timezone.utc)
    hours = (now - issued).total_seconds() / 3600
    expired = today > run.valid_to
    return {"age_hours": round(hours, 1), "is_stale": hours > s.stale_after_hours or expired, "window_expired": expired}


def run_out(run: AssessmentRun) -> dict:
    return {
        "run_id": run.run_id, "issue_date": run.issue_date, "valid_from": run.valid_from, "valid_to": run.valid_to,
        "mode": run.mode, "status": run.status, "n_areas": run.n_areas, "category_counts": run.category_counts,
        "data_kind": run.data_kind, "model": f"{run.model.model_name} v{run.model.version}" if run.model else None,
        "started_at": run.started_at, "finished_at": run.finished_at, "error_message": run.error_message,
        **run_age(run),
    }


def sector_ids_for(db: Session, area_id: int) -> list[int]:
    rows = db.execute(text(
        "SELECT s.area_id FROM geographic_areas s "
        "LEFT JOIN geographic_areas d ON d.area_id = s.parent_area_id "
        "WHERE s.administrative_level = 'sector' AND (s.area_id = :a OR d.area_id = :a OR d.parent_area_id = :a)"
    ), {"a": area_id}).all()
    return [r[0] for r in rows]


def area_or_404(db: Session, area_id: int) -> GeographicArea:
    a = db.get(GeographicArea, area_id)
    if a is None:
        raise HTTPException(404, "Area not found")
    return a


def district_of(db: Session, area_id: int) -> int | None:
    a = db.get(GeographicArea, area_id)
    if a is None:
        return None
    if a.administrative_level == "district":
        return a.area_id
    if a.administrative_level == "sector":
        return a.parent_area_id
    return None


def check_area_scope(db: Session, user: User, area_id: int) -> None:
    """District authorities may only open details inside their own district."""
    if user.role == "district_authority" and user.area_id is not None and district_of(db, area_id) != user.area_id:
        raise HTTPException(403, "District authority accounts can only view details for their own district")
