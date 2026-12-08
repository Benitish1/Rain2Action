import json

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..security import get_current_user
from .common import area_or_404

router = APIRouter(prefix="/areas", tags=["geography"])

EXPOSURE_COLS = ("area_km2, elevation, elevation_range, slope, steep_area_fraction, population_estimate, "
                 "population_density, health_facilities, schools, main_roads_km, land_cover, drainage_information")


@router.get("")
def list_areas(level: str | None = None, parent_id: int | None = None, db: Session = Depends(get_db),
               _: User = Depends(get_current_user)):
    rows = db.execute(text(
        "SELECT a.area_id, a.code, a.area_name, a.administrative_level, a.parent_area_id, p.area_name AS parent_name, "
        "ST_X(a.centroid) AS lon, ST_Y(a.centroid) AS lat "
        "FROM geographic_areas a LEFT JOIN geographic_areas p ON p.area_id = a.parent_area_id "
        "WHERE (CAST(:lvl AS text) IS NULL OR a.administrative_level = :lvl) "
        "AND (CAST(:pid AS int) IS NULL OR a.parent_area_id = :pid) ORDER BY a.area_name"
    ), {"lvl": level, "pid": parent_id}).mappings().all()
    return [dict(r) for r in rows]


_GEO_CACHE: dict[tuple[str, float], bytes] = {}


def clear_geo_cache() -> None:
    _GEO_CACHE.clear()


@router.get("/geojson")
def geojson(level: str = Query("sector", pattern="^(province|district|sector)$"),
            tolerance: float = Query(0.0008, ge=0, le=0.05), db: Session = Depends(get_db),
            _: User = Depends(get_current_user)):
    """Boundaries with exposure attributes. Static between data loads, so cached in memory."""
    key = (level, round(tolerance, 6))
    if key not in _GEO_CACHE:
        _GEO_CACHE[key] = json.dumps(_build_geojson(db, level, tolerance), default=float, separators=(",", ":")).encode()
    return Response(_GEO_CACHE[key], media_type="application/geo+json", headers={"Cache-Control": "private, max-age=3600"})


def _build_geojson(db: Session, level: str, tolerance: float) -> dict:
    rows = db.execute(text(
        "SELECT a.area_id, a.code, a.area_name, a.administrative_level, a.parent_area_id, "
        "d.parent_area_id AS grandparent_id, "
        "ST_AsGeoJSON(ST_SimplifyPreserveTopology(a.geometry, :tol), 5) AS g, "
        f"{', '.join('e.' + c.strip() for c in EXPOSURE_COLS.split(','))} "
        "FROM geographic_areas a LEFT JOIN geographic_areas d ON d.area_id = a.parent_area_id "
        "LEFT JOIN exposure_features e ON e.area_id = a.area_id WHERE a.administrative_level = :lvl"
    ), {"lvl": level, "tol": tolerance}).mappings().all()
    feats = []
    for r in rows:
        props = {k: v for k, v in r.items() if k != "g"}
        if level == "sector":
            props["district_id"], props["province_id"] = r["parent_area_id"], r["grandparent_id"]
        elif level == "district":
            props["district_id"], props["province_id"] = r["area_id"], r["parent_area_id"]
        else:
            props["province_id"] = r["area_id"]
        feats.append({"type": "Feature", "id": r["area_id"], "geometry": json.loads(r["g"]), "properties": props})
    return {"type": "FeatureCollection", "features": feats}


@router.get("/{area_id}")
def area_detail(area_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    a = area_or_404(db, area_id)
    ex = db.execute(text(f"SELECT {EXPOSURE_COLS}, sources FROM exposure_features WHERE area_id = :a"),
                    {"a": area_id}).mappings().first()
    chain = []
    p = a.parent
    while p is not None:
        chain.append({"area_id": p.area_id, "area_name": p.area_name, "level": p.administrative_level})
        p = p.parent
    children = db.execute(text(
        "SELECT area_id, area_name FROM geographic_areas WHERE parent_area_id = :a ORDER BY area_name"
    ), {"a": area_id}).mappings().all()
    return {"area_id": a.area_id, "code": a.code, "area_name": a.area_name, "level": a.administrative_level,
            "parents": chain, "children": [dict(c) for c in children], "exposure": dict(ex) if ex else None}
