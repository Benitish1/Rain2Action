"""Infrastructure exposure and spatial vulnerability (roads, facilities, rivers, land cover)."""

from __future__ import annotations

import gzip
import json
from functools import lru_cache

import pandas as pd
import yaml
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Dataset, ExposureFeature, GeographicArea

STEEP_DEG = 15.0
RIVER_BUFFER_M = 100.0
AT_RISK_SQL = f"(i.slope_deg >= {STEEP_DEG} OR i.river_distance_m <= {RIVER_BUFFER_M})"
SOURCES = {
    "main_roads_km": "OpenStreetMap motorway/trunk/primary/secondary (ODbL)",
    "infrastructure_information": "OpenStreetMap roads, facilities and waterways (ODbL); slope from Copernicus GLO-90",
    "land_cover": "ESA WorldCover 2021 v200 (CC BY 4.0)",
}
DATASETS = [
    dict(name="OpenStreetMap roads and waterways", category="infrastructure", data_kind="reference",
         source="OpenStreetMap contributors via Overpass API", source_url="https://www.openstreetmap.org", license="ODbL 1.0",
         spatial_coverage="Rwanda", spatial_resolution="Lines: tertiary roads and above; rivers, streams, canals",
         description="Road length by class, roads on steep ground, river density. Completeness varies by area.",
         suitable_for_training=True, training_notes="River density is used as a drainage indicator."),
    dict(name="ESA WorldCover 2021", category="terrain", data_kind="reference", source="European Space Agency WorldCover v200",
         source_url="https://esa-worldcover.org", license="CC BY 4.0", spatial_coverage="Rwanda",
         spatial_resolution="10 m, read at about 80 m", description="Share of each land-cover class per sector.",
         suitable_for_training=True),
]
SUM_KEYS = ("main_roads_km", "road_km", "steep_road_km", "at_risk_road_km", "waterway_km", "at_risk_facilities")


def load(db: Session) -> dict:
    """Load the committed layer into the database. Replaces earlier infrastructure rows."""
    processed = get_settings().data_dir / "processed"
    summary = json.loads((processed / "sector_exposure.json").read_text(encoding="utf-8"))
    feats = json.loads(gzip.decompress((processed / "infrastructure.geojson.gz").read_bytes()))["features"]
    for d in DATASETS:
        if not db.scalar(select(Dataset).where(Dataset.name == d["name"])):
            db.add(Dataset(**d))
    areas = {a.area_id: a for a in db.scalars(select(GeographicArea))}
    ids = {a.code: a.area_id for a in areas.values()}
    exposure = {e.area_id: e for e in db.scalars(select(ExposureFeature))}

    def assign(area_id: int, info: dict) -> None:
        ex = exposure[area_id]
        lc = info["land_cover"]
        ex.main_roads_km = info["main_roads_km"]
        ex.infrastructure_information = {k: v for k, v in info.items() if k != "main_roads_km"}
        ex.land_cover = max(lc, key=lc.get)
        ex.drainage_information = f"{info['waterway_km']:.0f} km of mapped rivers and streams ({info['drainage_density']:.2f} km per km²)"
        ex.sources = {**(ex.sources or {}), **SOURCES}

    parents: dict[int, list[tuple[float, dict]]] = {}
    for code, info in summary.items():
        aid = ids[code]
        assign(aid, info)
        district = areas[aid].parent_area_id
        for p in (district, areas[district].parent_area_id):
            parents.setdefault(p, []).append((exposure[aid].area_km2, info))
    for pid, items in parents.items():
        km2 = sum(a for a, _ in items)
        agg: dict = {k: round(sum(i[k] for _, i in items), 2) for k in SUM_KEYS}
        classes = {c for _, i in items for c in i["road_km_by_class"]}
        agg["road_km_by_class"] = {c: round(sum(i["road_km_by_class"].get(c, 0) for _, i in items), 2) for c in sorted(classes)}
        agg["drainage_density"] = round(agg["waterway_km"] / km2, 3)
        agg["land_cover"] = {c: round(sum(a * i["land_cover"][c] for a, i in items) / km2, 3) for c in items[0][1]["land_cover"]}
        assign(pid, agg)

    db.execute(text("DELETE FROM infrastructure_assets"))
    db.execute(text(
        "INSERT INTO infrastructure_assets (area_id, kind, asset_class, name, length_km, slope_deg, river_distance_m, geometry) "
        "VALUES (:area_id, :kind, :asset_class, :name, :length_km, :slope_deg, :river_distance_m, "
        "ST_SetSRID(ST_GeomFromGeoJSON(:g), 4326))"
    ), [{**{k: v for k, v in f["properties"].items() if k != "code"}, "area_id": ids[f["properties"]["code"]],
         "g": json.dumps(f["geometry"])} for f in feats])
    db.commit()
    return {"assets": len(feats), "sectors": len(summary)}


# --------------------------------------------------------------------------- vulnerability


@lru_cache
def vulnerability_config() -> dict:
    return yaml.safe_load((get_settings().rules_dir / "vulnerability.yaml").read_text(encoding="utf-8"))


def exposure_frame(db: Session) -> pd.DataFrame:
    """One row per sector with names, exposure columns and the flattened infrastructure summary."""
    df = pd.read_sql(text(
        "SELECT s.area_id, s.area_name, d.area_id AS district_id, d.area_name AS district, p.area_id AS province_id, "
        "p.area_name AS province, e.area_km2, e.population_estimate, e.population_density, e.steep_area_fraction, "
        "e.health_facilities, e.schools, e.main_roads_km, e.infrastructure_information AS info "
        "FROM geographic_areas s JOIN exposure_features e ON e.area_id = s.area_id "
        "JOIN geographic_areas d ON d.area_id = s.parent_area_id JOIN geographic_areas p ON p.area_id = d.parent_area_id "
        "WHERE s.administrative_level = 'sector' ORDER BY s.area_id"), db.connection())
    info = [i or {} for i in df.pop("info")]
    for k in ("road_km", "steep_road_km", "at_risk_road_km", "waterway_km", "drainage_density", "at_risk_facilities"):
        df[k] = pd.Series([i.get(k) for i in info], dtype=float)
    for k in ("tree_cover", "cropland", "built_up"):
        df[k] = pd.Series([(i.get("land_cover") or {}).get(k) for i in info], dtype=float)
    df["health_per_10k"] = df.health_facilities.astype(float) / df.population_estimate * 10_000
    df["road_density"] = df.road_km / df.area_km2
    return df


def vulnerability(df: pd.DataFrame, cfg: dict | None = None) -> pd.DataFrame:
    """Add pillar scores, the index and its class. A sector with a missing pillar gets no index."""
    cfg = cfg or vulnerability_config()
    out = df.copy()
    total = sum(p["weight"] for p in cfg["pillars"].values())
    index = pd.Series(0.0, index=df.index)
    for key, pillar in cfg["pillars"].items():
        ranks = [df[name].rank(pct=True, ascending=ind["direction"] == "high") * 100 for name, ind in pillar["indicators"].items()]
        out[key] = pd.concat(ranks, axis=1).mean(axis=1, skipna=False).round(1)
        index += out[key] * pillar["weight"] / total
    out["index"] = index.round(1)

    def cls(v):
        return None if pd.isna(v) else next(c["name"] for c in cfg["classes"] if v >= c["min"])

    out["vulnerability_class"] = [cls(v) for v in out["index"]]
    return out


def records(df: pd.DataFrame) -> list[dict]:
    return json.loads(df.to_json(orient="records"))


# ------------------------------------------------------------------- exposure to a given run


def exposed_assets(db: Session, run_id: int, categories: list[str], area_ids: list[int] | None = None, limit: int = 40) -> dict:
    """What stands inside the sectors assessed at these categories, and which assets to check first."""
    params = {"run": run_id, "cats": categories, "ids": area_ids, "lim": limit}
    scope = "FROM risk_assessments a JOIN exposure_features e ON e.area_id = a.area_id " \
            "WHERE a.run_id = :run AND a.risk_category = ANY(:cats) AND (CAST(:ids AS int[]) IS NULL OR a.area_id = ANY(:ids))"

    def info(k):
        return f"COALESCE(SUM((e.infrastructure_information->>'{k}')::float), 0) AS {k}"

    totals = dict(db.execute(text(
        "SELECT count(*) AS sectors, SUM(e.population_estimate) AS population, SUM(e.health_facilities) AS health_facilities, "
        f"SUM(e.schools) AS schools, SUM(e.main_roads_km) AS main_roads_km, {info('road_km')}, {info('at_risk_road_km')}, "
        f"{info('at_risk_facilities')} {scope}"), params).mappings().one())
    assets = [dict(r) for r in db.execute(text(
        "SELECT i.asset_id, i.kind, i.asset_class, i.name, i.length_km, i.slope_deg, i.river_distance_m, s.area_name, "
        "d.area_name AS district, a.risk_category, a.risk_score, a.assessment_id FROM risk_assessments a "
        "JOIN infrastructure_assets i ON i.area_id = a.area_id JOIN geographic_areas s ON s.area_id = a.area_id "
        "JOIN geographic_areas d ON d.area_id = s.parent_area_id "
        f"WHERE a.run_id = :run AND a.risk_category = ANY(:cats) AND {AT_RISK_SQL} "
        "AND (CAST(:ids AS int[]) IS NULL OR a.area_id = ANY(:ids)) "
        "ORDER BY a.risk_score DESC, (i.kind = 'health') DESC, i.slope_deg DESC NULLS LAST LIMIT :lim"), params).mappings()]
    return {"totals": totals, "assets": assets}
