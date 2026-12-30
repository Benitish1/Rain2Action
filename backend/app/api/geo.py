"""Infrastructure exposure and spatial vulnerability."""

import json

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..security import require
from ..services import infrastructure as infra
from .common import check_area_scope, get_run, run_out, sector_ids_for

router = APIRouter(prefix="/geo", tags=["exposure and vulnerability"])


@router.get("/vulnerability")
def vulnerability(db: Session = Depends(get_db), _: User = Depends(require("view_details"))):
    cfg = infra.vulnerability_config()
    df = infra.vulnerability(infra.exposure_frame(db)).sort_values("index", ascending=False, na_position="last")
    return {"approval_status": cfg["approval_status"], "pillars": cfg["pillars"], "classes": cfg["classes"],
            "note": "Relative ranking of Rwandan sectors, not a probability of damage. Weights are placeholders.",
            "areas": infra.records(df)}


@router.get("/infrastructure")
def infrastructure(area_id: int, db: Session = Depends(get_db), user: User = Depends(require("view_details"))):
    """Roads and facilities of one district or sector as GeoJSON."""
    check_area_scope(db, user, area_id)
    rows = db.execute(text(
        "SELECT i.asset_id, i.area_id, i.kind, i.asset_class, i.name, i.length_km, i.slope_deg, i.river_distance_m, "
        f"COALESCE({infra.AT_RISK_SQL}, false) AS at_risk, ST_AsGeoJSON(i.geometry, 5) AS g "
        "FROM infrastructure_assets i WHERE i.area_id = ANY(:ids)"), {"ids": sector_ids_for(db, area_id)}).mappings()
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": json.loads(r["g"]), "properties": {k: v for k, v in r.items() if k != "g"}} for r in rows]}


@router.get("/exposure")
def exposure(run_id: int | None = None, category: list[str] = Query(["High", "Very High"]), limit: int = Query(40, ge=1, le=300),
             db: Session = Depends(get_db), user: User = Depends(require("view_details"))):
    """People, roads and facilities inside the sectors at risk in one assessment run."""
    run = get_run(db, run_id)
    ids = sector_ids_for(db, user.area_id) if user.role == "district_authority" and user.area_id else None
    return {"run": run_out(run), "categories": category, "criteria": {"steep_deg": infra.STEEP_DEG, "river_m": infra.RIVER_BUFFER_M},
            "note": "Located in the area, not confirmed damage. Near-river distance is a screening rule, not a flood map.",
            **infra.exposed_assets(db, run.run_id, category, ids, limit)}
