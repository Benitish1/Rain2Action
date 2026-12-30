"""Real climate data: source freshness, sync, and comparison between products."""

import threading
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import SessionLocal, get_db
from ..models import User
from ..security import audit, get_current_user, require
from ..services import climate, monitoring
from .common import area_or_404, sector_ids_for

router = APIRouter(prefix="/climate", tags=["real climate data"])

_job = {"running": False, "error": None}
_job_lock = threading.Lock()


@router.get("/sources")
def sources(db: Session = Depends(get_db), _: User = Depends(require("view_data_management"))):
    s = get_settings()
    return {"sources": climate.freshness(db), "job": _job, "demo_mode": s.demo_mode,
            "schedule": {"enabled": s.scheduler_enabled, "every_hours": s.climate_sync_hours}}


class SourceIn(BaseModel):
    enabled: bool


@router.patch("/sources/{key}")
def set_source(key: str, body: SourceIn, db: Session = Depends(get_db), user: User = Depends(require("import_data"))):
    if key not in climate.SOURCES:
        raise HTTPException(404, "Unknown source")
    climate.source_state(db, key).enabled = body.enabled
    audit(db, user, "source_updated", "data_source", key, {"enabled": body.enabled})
    db.commit()
    return {"source_key": key, "enabled": body.enabled}


class SyncIn(BaseModel):
    source_key: str = "chirps_v3"
    start: date | None = None
    end: date | None = None


def _run(body: SyncIn, user_id: int) -> None:
    db = SessionLocal()
    try:
        if body.source_key == "chirps_v3":
            imp = climate.run_locked(db, climate.sync_chirps, body.start, body.end, user_id)
        else:
            imp = climate.run_locked(db, climate.sync_meteo_rwanda, user_id)
        if not get_settings().demo_mode and imp.status != "failed":
            climate.promote(db, body.start, body.end)
        _job["error"] = imp.error_message
    except Exception as e:
        _job["error"] = str(e)[:300]
    finally:
        _job["running"] = False
        db.close()


@router.post("/sync", status_code=202)
def sync(body: SyncIn, db: Session = Depends(get_db), user: User = Depends(require("import_data"))):
    """Fetch in the background. Progress and results appear in the import history."""
    if body.source_key not in climate.SOURCES:
        raise HTTPException(404, "Unknown source")
    if body.source_key == "meteo_rwanda" and not get_settings().meteo_rwanda_url:
        raise HTTPException(409, "No Meteo Rwanda feed is configured. Import the station file under Imports instead.")
    if body.start and (body.start < date(1998, 1, 1) or (body.end and body.end < body.start)):
        raise HTTPException(422, "Choose a start date from 1998 onwards that is not after the end date")
    with _job_lock:
        if _job["running"]:
            raise HTTPException(409, "A sync is already running")
        _job.update(running=True, error=None)
    audit(db, user, "climate_sync", "data_source", body.source_key, body.model_dump(mode="json"))
    db.commit()
    threading.Thread(target=_run, args=(body, user.user_id), daemon=True).start()
    return {"status": "started"}


@router.get("/series")
def series(area_id: int, days: int = Query(90, ge=7, le=1100), db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """Area-weighted daily rainfall of each real product, ending at the latest day available."""
    a = area_or_404(db, area_id)
    rows = db.execute(text(
        "SELECT p.product, p.date, SUM(p.rainfall_mm * e.area_km2) / SUM(e.area_km2) AS mm, bool_and(p.stage='final') AS final "
        "FROM rainfall_products p JOIN exposure_features e ON e.area_id = p.area_id WHERE p.area_id = ANY(:ids) "
        "AND p.date > (SELECT max(date) FROM rainfall_products) - :n GROUP BY 1, 2 ORDER BY 2"),
        {"ids": sector_ids_for(db, area_id), "n": days}).all()
    out: dict[str, list] = {}
    for p, d, mm, final in rows:
        out.setdefault(p, []).append({"date": d, "rainfall_mm": round(mm, 1), "final": final})
    return {"area_name": a.area_name, "products": out, "labels": {k: v["label"] for k, v in climate.SOURCES.items()}}


@router.get("/validation")
def validation(db: Session = Depends(get_db), _: User = Depends(require("view_data_management"))):
    return {"gauge_comparison": climate.compare_sources(db), "simulation_realism": monitoring.simulation_realism(db)}
