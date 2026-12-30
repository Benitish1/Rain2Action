from datetime import date, datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import DataImport, Dataset, User
from ..security import audit, require
from ..services import ingestion

router = APIRouter(prefix="/data", tags=["data management"])

DATA_KINDS = {"observed", "forecast", "simulated", "reported", "derived", "reference"}
MAX_UPLOAD = 200 * 1024 * 1024


def ds_out(d: Dataset, counts: dict | None = None) -> dict:
    return {
        "dataset_id": d.dataset_id, "name": d.name, "category": d.category, "data_kind": d.data_kind,
        "source": d.source, "source_url": d.source_url, "license": d.license, "description": d.description,
        "spatial_coverage": d.spatial_coverage, "spatial_resolution": d.spatial_resolution,
        "temporal_coverage_start": d.temporal_coverage_start, "temporal_coverage_end": d.temporal_coverage_end,
        "temporal_resolution": d.temporal_resolution, "collected_at": d.collected_at,
        "suitable_for_training": d.suitable_for_training, "training_notes": d.training_notes,
        "created_at": d.created_at, "records": (counts or {}).get(d.dataset_id),
    }


@router.get("/datasets")
def datasets(db: Session = Depends(get_db), _: User = Depends(require("view_data_management"))):
    counts: dict[int, int] = {}
    approx: set[int] = set()
    # Small tables: exact counts.
    for tbl in ("weather_observations", "impact_reports", "geographic_areas"):
        for dsid, n in db.execute(text(f"SELECT dataset_id, count(*) FROM {tbl} WHERE dataset_id IS NOT NULL GROUP BY 1")):
            counts[dsid] = counts.get(dsid, 0) + n
    # Multi-million-row tables: planner statistics (refreshed by ANALYZE), shown as approximate.
    for tbl in ("area_rainfall_daily", "weather_forecasts"):
        row = db.execute(text(
            "SELECT c.reltuples, s.most_common_vals::text, s.most_common_freqs, s.null_frac FROM pg_class c "
            "LEFT JOIN pg_stats s ON s.tablename = c.relname AND s.attname = 'dataset_id' WHERE c.relname = :t"
        ), {"t": tbl}).first()
        if row and row[0] and row[0] > 0:
            if row[1]:
                vals = [int(v) for v in row[1].strip("{}").split(",") if v]
                for v, f in zip(vals, row[2]):
                    counts[v] = counts.get(v, 0) + int(round(row[0] * f))
                    approx.add(v)
    return [{**ds_out(d, counts), "records_approximate": d.dataset_id in approx}
            for d in db.scalars(select(Dataset).order_by(Dataset.dataset_id))]


class DatasetIn(BaseModel):
    name: str = Field(min_length=3, max_length=200)
    category: str
    data_kind: str
    source: str = Field(min_length=2)
    source_url: str | None = None
    license: str | None = None
    description: str | None = None
    spatial_coverage: str | None = None
    spatial_resolution: str | None = None
    temporal_resolution: str | None = None
    collected_at: date | None = None
    suitable_for_training: bool = False
    training_notes: str | None = None


@router.post("/datasets", status_code=201)
def create_dataset(body: DatasetIn, db: Session = Depends(get_db), user: User = Depends(require("import_data"))):
    if body.data_kind not in DATA_KINDS:
        raise HTTPException(422, f"data_kind must be one of {sorted(DATA_KINDS)}")
    if db.scalar(select(Dataset).where(Dataset.name == body.name)):
        raise HTTPException(409, "A dataset with this name already exists")
    d = Dataset(**body.model_dump())
    db.add(d)
    db.flush()
    audit(db, user, "dataset_registered", "dataset", d.dataset_id, body.model_dump(mode="json"))
    db.commit()
    return ds_out(d)


def imp_out(i: DataImport, full: bool = False) -> dict:
    out = {
        "import_id": i.import_id, "dataset_id": i.dataset_id, "dataset": i.dataset.name if i.dataset else None,
        "data_kind": i.dataset.data_kind if i.dataset else None, "import_type": i.import_type, "filename": i.filename,
        "file_format": i.file_format, "status": i.status, "rows_total": i.rows_total, "rows_accepted": i.rows_accepted,
        "rows_rejected": i.rows_rejected, "issue_counts": i.issue_counts, "error_message": i.error_message,
        "started_at": i.started_at, "finished_at": i.finished_at,
    }
    if full:
        out["issues"] = i.issues
    return out


@router.get("/imports")
def imports(db: Session = Depends(get_db), _: User = Depends(require("view_data_management"))):
    return [imp_out(i) for i in db.scalars(select(DataImport).order_by(DataImport.started_at.desc()).limit(100))]


@router.get("/imports/{import_id}")
def import_detail(import_id: int, db: Session = Depends(get_db), _: User = Depends(require("view_data_management"))):
    i = db.get(DataImport, import_id)
    if i is None:
        raise HTTPException(404, "Import not found")
    return imp_out(i, full=True)


@router.post("/import", status_code=201)
async def upload(
    file: UploadFile = File(...),
    import_type: str = Form(...),
    dataset_id: int = Form(...),
    grid_date: date | None = Form(None),
    db: Session = Depends(get_db),
    user: User = Depends(require("import_data")),
):
    """Import a file into a registered dataset. Validation results are stored with the import."""
    ds = db.get(Dataset, dataset_id)
    if ds is None:
        raise HTTPException(404, "Register the dataset first (source, licence, coverage)")
    content = await file.read(MAX_UPLOAD + 1)
    if len(content) > MAX_UPLOAD:
        raise HTTPException(413, "File too large (max 200 MB)")
    s = get_settings()
    now = datetime.combine(date.fromisoformat(s.reference_date), datetime.max.time(), tzinfo=timezone.utc) \
        if s.demo_mode else datetime.now(timezone.utc)
    imp = ingestion.run_import(db, content=content, filename=Path(file.filename or "upload").name, import_type=import_type,
                               dataset=ds, user_id=user.user_id, now=now, grid_date=grid_date)
    audit(db, user, "data_import", "data_import", imp.import_id,
          {"filename": imp.filename, "status": imp.status, "accepted": imp.rows_accepted, "rejected": imp.rows_rejected})
    db.commit()
    return imp_out(imp, full=True)


@router.get("/import-types")
def import_types(_: User = Depends(require("view_data_management"))):
    return [{"import_type": k, "required_columns": v["required"], "optional_columns": v["optional"],
             "formats": sorted(v["formats"])} for k, v in ingestion.SCHEMAS.items()]


@router.get("/quality")
def quality(db: Session = Depends(get_db), _: User = Depends(require("view_data_management"))):
    """Observation completeness by district over the last 30 days, and suspect values."""
    today = date.fromisoformat(get_settings().reference_date)
    rows = db.execute(text(
        "SELECT d.area_id, d.area_name AS district, p.area_name AS province, "
        "count(r.rainfall_mm)::float / NULLIF(count(*), 0) AS completeness_30d, "
        "count(r.rainfall_mm) FILTER (WHERE r.date > :d7)::float / NULLIF(count(*) FILTER (WHERE r.date > :d7), 0) AS completeness_7d, "
        "count(*) FILTER (WHERE r.quality_status = 'suspect') AS suspect_values, max(r.date) FILTER (WHERE r.rainfall_mm IS NOT NULL) AS latest "
        "FROM area_rainfall_daily r JOIN geographic_areas s ON s.area_id = r.area_id "
        "JOIN geographic_areas d ON d.area_id = s.parent_area_id JOIN geographic_areas p ON p.area_id = d.parent_area_id "
        "WHERE r.date > :d30 GROUP BY d.area_id, d.area_name, p.area_name ORDER BY completeness_7d, district"
    ), {"d7": date.fromordinal(today.toordinal() - 7), "d30": date.fromordinal(today.toordinal() - 30)}).mappings().all()
    return [dict(r) for r in rows]


SAMPLES = {
    "station_observations.csv": "Station observations with deliberate errors to demonstrate validation",
    "impact_reports.geojson": "Impact reports as GeoJSON points",
    "forecasts_72h.csv": "72 h sector forecasts",
}


@router.get("/samples")
def samples(_: User = Depends(require("view_data_management"))):
    return [{"name": k, "description": v} for k, v in SAMPLES.items()]


@router.get("/samples/{name}")
def sample(name: str, _: User = Depends(require("view_data_management"))):
    if name not in SAMPLES:
        raise HTTPException(404, "Unknown sample")
    return FileResponse(get_settings().data_dir / "samples" / name, filename=name)
