"""Build a complete demonstration database.

    python scripts/seed.py            # full rebuild: DROPS ALL TABLES, including synced CHIRPS data and community reports
    python scripts/seed.py --no-backtest
    python scripts/seed.py --start-year 2024   # ~3 years of history: fits a 0.5 GB free database

Steps: schema -> dataset registry -> real geography & exposure -> simulated rainfall,
forecasts and impacts -> placeholder thresholds -> demo users -> train model ->
backtest assessments -> today's operational assessment.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings  # noqa: E402
from app.db import SessionLocal, engine, init_db  # noqa: E402
from app.models import (  # noqa: E402
    Dataset,
    ExposureFeature,
    GeographicArea,
    RainfallThreshold,
    User,
)
from app.security import hash_password  # noqa: E402
from app.services import infrastructure, risk_model  # noqa: E402
from app.services.assessment import run_assessments  # noqa: E402
from app.services.simulation import SIM_SOURCE, simulate  # noqa: E402

DEMO_PASSWORD = "Rain2Action!demo"
SIM_START = date(2014, 1, 1)

DATASETS = [
    dict(name="geoBoundaries RWA ADM1-ADM3", category="boundaries", data_kind="reference",
         source="geoBoundaries gbOpen (Rwanda Geo Portal / Open Data Rwanda)", source_url="https://www.geoboundaries.org",
         license="CC BY 4.0", spatial_coverage="Rwanda", spatial_resolution="Provinces (5), districts (30), sectors (416)",
         description="Administrative boundaries, simplified geometry.", suitable_for_training=True),
    dict(name="Copernicus GLO-90 DEM", category="terrain", data_kind="reference",
         source="European Space Agency / Copernicus (AWS open data)", source_url="https://registry.opendata.aws/copernicus-dem/",
         license="Copernicus DEM licence (free, attribution required)", spatial_coverage="Rwanda",
         spatial_resolution="90 m", description="Digital surface model; zonal mean elevation and slope per sector.",
         suitable_for_training=True,
         training_notes="Surface model: canopy and buildings bias elevation and slope slightly."),
    dict(name="WorldPop 2020 UN-adjusted", category="population", data_kind="reference",
         source="WorldPop, University of Southampton", source_url="https://www.worldpop.org",
         license="CC BY 4.0", spatial_coverage="Rwanda", spatial_resolution="100 m", temporal_resolution="2020 estimate",
         description="Modelled population counts, summed per sector.", suitable_for_training=True),
    dict(name="OpenStreetMap health facilities & schools", category="infrastructure", data_kind="reference",
         source="OpenStreetMap contributors via Overpass API", source_url="https://www.openstreetmap.org",
         license="ODbL 1.0", spatial_coverage="Rwanda", spatial_resolution="Point features",
         description="Counts per sector. Completeness varies by area.", suitable_for_training=False,
         training_notes="Used for exposure summaries only."),
    dict(name="Simulated areal rainfall (demo)", category="rainfall", data_kind="simulated",
         source=SIM_SOURCE, license="n/a", spatial_coverage="Rwanda, 416 sectors", spatial_resolution="Sector mean",
         temporal_resolution="Daily", description="Synthetic daily rainfall with Rwanda's bimodal seasonality. "
         "DEMONSTRATION ONLY: replace with Meteo Rwanda station data or CHIRPS.", suitable_for_training=False,
         training_notes="Used to demonstrate the pipeline; not suitable for operational model training."),
    dict(name="Simulated 72 h forecasts (demo)", category="forecast", data_kind="simulated",
         source=SIM_SOURCE, license="n/a", spatial_coverage="Rwanda, 416 sectors", spatial_resolution="Sector mean",
         temporal_resolution="Daily issue, 72 h accumulation", description="Synthetic hindcasts (simulated rainfall plus forecast error).",
         suitable_for_training=False),
    dict(name="Simulated impact reports (demo)", category="impacts", data_kind="simulated",
         source=SIM_SOURCE, license="n/a", spatial_coverage="Rwanda, 416 sectors", description="Synthetic flood / landslide reports "
         "generated from rainfall, slope and population. Must be replaced with verified MINEMA records.",
         suitable_for_training=False),
]

USERS = [
    ("System Administrator", "admin@rain2action.demo", "admin", None),
    ("Duty Meteorologist", "meteorologist@rain2action.demo", "meteorologist", None),
    ("Disaster Management Officer", "officer@rain2action.demo", "disaster_officer", None),
    ("Rubavu District Authority", "rubavu@rain2action.demo", "district_authority", "RW-D-rubavu"),
    ("Research Analyst", "analyst@rain2action.demo", "researcher", None),
    ("Public Viewer", "viewer@rain2action.demo", "viewer", None),
]


def log(msg: str, t0: float) -> None:
    print(f"[{time.time() - t0:6.1f}s] {msg}", flush=True)


def copy_rows(table: str, columns: list[str], df: pd.DataFrame, batch: int = 100_000) -> None:
    raw = engine.raw_connection()
    try:
        with raw.cursor() as cur:
            # bulk load: skip per-row foreign-key triggers (data is generated from the same DB ids).
            # Needs superuser; managed hosts such as Neon refuse it, and the load just runs slower.
            try:
                cur.execute("SET session_replication_role = replica")
            except Exception:
                raw.rollback()
            with cur.copy(f"COPY {table} ({', '.join(columns)}) FROM STDIN WITH (FORMAT csv, NULL '\\N')") as cp:
                for start in range(0, len(df), batch):  # stream in batches so memory stays bounded
                    cp.write(df.iloc[start:start + batch].to_csv(index=False, header=False, na_rep="\\N"))
        raw.commit()
    finally:
        raw.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backtest-days", type=int, default=60)
    ap.add_argument("--no-backtest", action="store_true")
    ap.add_argument("--start-year", type=int, default=SIM_START.year,
                    help="first year of simulated history (default 2014, ~1.1 GB; 2024 gives ~3 years, ~0.3 GB)")
    args = ap.parse_args()
    sim_start = date(args.start_year, 1, 1)
    settings = get_settings()
    ref = date.fromisoformat(settings.reference_date)
    t0 = time.time()

    log("Creating schema (dropping existing tables)", t0)
    init_db(drop=True)
    db = SessionLocal()

    ds = {}
    for d in DATASETS:
        obj = Dataset(**d, collected_at=date(2026, 12, 8))
        db.add(obj)
        ds[d["category"] + ":" + d["data_kind"]] = obj
    db.flush()

    log("Loading geography and exposure", t0)
    areas = gpd.read_file(settings.data_dir / "processed" / "areas.geojson")
    sources = json.loads((settings.data_dir / "processed" / "areas_sources.json").read_text())
    ids: dict[str, int] = {}
    for level in ["province", "district", "sector"]:
        for _, r in areas[areas.level == level].iterrows():
            g = GeographicArea(
                code=r.code, area_name=r["name"], administrative_level=level,
                parent_area_id=ids.get(r.parent_code) if isinstance(r.parent_code, str) else None,
                geometry=f"SRID=4326;{r.geometry.wkt}",
                centroid=f"SRID=4326;{r.geometry.representative_point().wkt}",
                dataset_id=ds["boundaries:reference"].dataset_id,
            )
            db.add(g)
            db.flush()
            ids[r.code] = g.area_id

            def val(c):
                v = r.get(c)
                return None if v is None or (isinstance(v, float) and np.isnan(v)) else float(v)

            db.add(ExposureFeature(
                area_id=g.area_id, area_km2=val("area_km2"), elevation=val("elevation"),
                elevation_range=val("elevation_range"), slope=val("slope"),
                steep_area_fraction=val("steep_area_fraction"), population_estimate=val("population_estimate"),
                population_density=val("population_density"),
                health_facilities=None if val("health_facilities") is None else int(val("health_facilities")),
                schools=None if val("schools") is None else int(val("schools")),
                main_roads_km=val("main_roads_km"), land_cover=None, drainage_information=None, sources=sources,
            ))
    db.commit()

    log(f"  infrastructure layer: {infrastructure.load(db)}", t0)

    log("Simulating rainfall, forecasts and impacts (DEMO DATA)", t0)
    sec = areas[areas.level == "sector"].copy()
    pts = sec.geometry.representative_point()
    sec["lon"], sec["lat"] = pts.x, pts.y
    sec["district_code"] = sec.parent_code
    sim = simulate(sec[["code", "district_code", "lon", "lat", "elevation", "slope", "steep_area_fraction",
                        "population_density"]], sim_start, ref)

    area_idx = np.array([ids[c] for c in sim.codes])
    n_d, n_s = sim.observed.shape
    dates = np.repeat(sim.dates.date, n_s)
    rain = pd.DataFrame({
        "area_id": np.tile(area_idx, n_d), "date": dates, "rainfall_mm": sim.observed.ravel(),
        "data_kind": "simulated", "source": SIM_SOURCE, "quality_status": "valid",
        "dataset_id": ds["rainfall:simulated"].dataset_id,
    })
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE area_rainfall_daily DROP CONSTRAINT area_rainfall_daily_pkey"))
        conn.execute(text("DROP INDEX IF EXISTS ix_area_rainfall_daily_date"))
    # area-major order: each sector's history is stored contiguously, so per-area reads touch few pages
    rain = rain.sort_values(["area_id", "date"], kind="stable")
    copy_rows("area_rainfall_daily", list(rain.columns), rain)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE area_rainfall_daily ADD PRIMARY KEY (area_id, date)"))
        conn.execute(text("CREATE INDEX ix_area_rainfall_daily_date ON area_rainfall_daily (date)"))
    log(f"  area_rainfall_daily: {len(rain):,} rows", t0)

    issue = pd.to_datetime(dates) + pd.Timedelta(hours=18)
    fc = pd.DataFrame({
        "area_id": np.tile(area_idx, n_d),
        "issue_time": issue.tz_localize("UTC"),
        "valid_start": (pd.to_datetime(dates) + pd.Timedelta(days=1)).tz_localize("UTC"),
        "valid_end": (pd.to_datetime(dates) + pd.Timedelta(days=4)).tz_localize("UTC"),
        "forecast_horizon": 72, "rainfall_estimate": sim.forecast72.ravel(),
        "forecast_source": SIM_SOURCE, "data_kind": "simulated", "dataset_id": ds["forecast:simulated"].dataset_id,
    })
    with engine.begin() as conn:  # index rebuilt once after the load instead of per row
        conn.execute(text("ALTER TABLE weather_forecasts DROP CONSTRAINT uq_forecast"))
        conn.execute(text("DROP INDEX IF EXISTS ix_forecast_area_issue"))
    fc = fc.sort_values(["area_id", "issue_time"], kind="stable")
    copy_rows("weather_forecasts", list(fc.columns), fc)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE weather_forecasts ADD CONSTRAINT uq_forecast "
                          "UNIQUE (area_id, issue_time, valid_start, valid_end, forecast_source)"))
        conn.execute(text("CREATE INDEX ix_forecast_area_issue ON weather_forecasts (area_id, issue_time)"))
    log(f"  weather_forecasts: {len(fc):,} rows", t0)

    imp = sim.impacts.copy()
    imp["area_id"] = imp.code.map(ids)
    imp["event_time"] = (pd.to_datetime(imp.event_date) + pd.Timedelta(hours=14)).dt.tz_localize("UTC")
    imp = imp.assign(verification_status="simulated", data_source=SIM_SOURCE, data_kind="simulated",
                     dataset_id=ds["impacts:simulated"].dataset_id)
    cols = ["area_id", "event_time", "impact_category", "description", "severity", "verification_status",
            "data_source", "data_kind", "dataset_id"]
    copy_rows("impact_reports", cols, imp[cols])
    log(f"  impact_reports: {len(imp):,} rows ({len(imp) / ((ref - sim_start).days / 365.25):.0f}/year)", t0)

    db.commit()
    with engine.begin() as conn:
        for tbl in ("area_rainfall_daily", "weather_forecasts", "impact_reports"):
            conn.execute(text(f"ANALYZE {tbl}"))
    for d in db.query(Dataset).filter(Dataset.data_kind == "simulated"):
        d.temporal_coverage_start, d.temporal_coverage_end = sim_start, ref
        d.description = (d.description or "") + " " + sim.scenario_note if d.category == "forecast" else d.description

    log("Thresholds and users", t0)
    for name, hours, mm, level in [("Heavy rainfall (24 h)", 24, 50, "advisory"),
                                   ("Very heavy rainfall (24 h)", 24, 80, "watch"),
                                   ("Heavy rainfall (72 h)", 72, 80, "advisory"),
                                   ("Very heavy rainfall (72 h)", 72, 120, "watch")]:
        db.add(RainfallThreshold(name=name, accumulation_hours=hours, threshold_mm=mm, level=level,
                                 approval_status="placeholder",
                                 notes="Prototype placeholder: must be set and approved by Meteo Rwanda."))
    pw = hash_password(DEMO_PASSWORD)
    for full, email, role, area in USERS:
        db.add(User(full_name=full, email=email, password_hash=pw, role=role, account_status="active",
                    area_id=ids.get(area) if area else None, organization="Rain2Action demo"))
    db.commit()

    log("Training model (this takes a minute)", t0)
    split = {}
    if sim_start > SIM_START:  # short history: train on all but the last two years, validate, then test
        split = dict(train_end=date(ref.year - 2, 12, 31), val_end=date(ref.year - 1, 12, 31))
        if split["train_end"] < sim_start:
            raise SystemExit("--start-year leaves no training years; use at least 3 years of history")
    rec = risk_model.train_and_register(db, version="0.2.0", **split)
    log(f"  active model {rec.version} ({rec.algorithm}); test metrics: {risk_model.summarize(rec)}", t0)

    from app.services.features import load_cube

    sector_ids = sorted(ids[c] for c in sim.codes)
    cube = load_cube(db, sector_ids)
    if not args.no_backtest:
        days = [ref - timedelta(days=k) for k in range(args.backtest_days, 0, -1)]
        log(f"Backtest assessments for {len(days)} days", t0)
        run_assessments(db, days, mode="backtest", cube=cube)
    log("Operational assessment for the reference date", t0)
    run = run_assessments(db, [ref], mode="operational", cube=cube)[0]
    log(f"  categories: {run.category_counts}", t0)
    db.close()
    log("Done. Demo login: admin@rain2action.demo / " + DEMO_PASSWORD, t0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
