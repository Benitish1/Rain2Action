"""Data ingestion and validation (FR-005 to FR-009, NFR-004/005).

Supported import types and formats:

  station_observations   CSV / JSON / GeoJSON   station_id, latitude, longitude, observation_time, rainfall_mm
                                                [station_name, temperature, humidity]
  area_rainfall          CSV / JSON             area_code, date, rainfall_mm
  forecasts              CSV / JSON             area_code, issue_time, valid_start, valid_end, rainfall_mm
  impact_reports         CSV / JSON / GeoJSON   event_time, impact_category, (area_code | latitude+longitude)
                                                [description, severity, verification_status]
  rainfall_grid          NetCDF / GeoTIFF       gridded daily rainfall (e.g. CHIRPS), averaged per sector
"""

from __future__ import annotations

import io
import json
import re
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import DataImport, Dataset

RWANDA_BBOX = (28.85, -2.85, 30.90, -1.04)  # lon_min, lat_min, lon_max, lat_max (with a small margin)
MAX_DAILY_RAIN = 400.0  # mm/day: values above are rejected as physically implausible for Rwanda
SUSPECT_DAILY_RAIN = 150.0  # mm/day: accepted but flagged for review

SCHEMAS = {
    "station_observations": {"required": ["station_id", "latitude", "longitude", "observation_time", "rainfall_mm"],
                             "optional": ["station_name", "temperature", "humidity"], "formats": {"csv", "json", "geojson"}},
    "area_rainfall": {"required": ["area_code", "date", "rainfall_mm"], "optional": [], "formats": {"csv", "json"}},
    "forecasts": {"required": ["area_code", "issue_time", "valid_start", "valid_end", "rainfall_mm"], "optional": [],
                  "formats": {"csv", "json"}},
    "impact_reports": {"required": ["event_time", "impact_category"],
                       "optional": ["area_code", "latitude", "longitude", "description", "severity", "verification_status"],
                       "formats": {"csv", "json", "geojson"}},
    "rainfall_grid": {"required": [], "optional": [], "formats": {"netcdf", "geotiff"}},
}
ALIASES = {
    "lat": "latitude", "lon": "longitude", "lng": "longitude", "long": "longitude",
    "rain": "rainfall_mm", "rainfall": "rainfall_mm", "precip": "rainfall_mm", "precipitation": "rainfall_mm",
    "rainfall_amount": "rainfall_mm", "time": "observation_time", "datetime": "observation_time", "timestamp": "observation_time",
    "station": "station_id", "station_code": "station_id", "sector_code": "area_code", "code": "area_code",
    "temp": "temperature", "rh": "humidity",
}
IMPACT_CATEGORIES = {"flooding", "urban_flooding", "flash_flood", "landslide", "infrastructure_damage", "crop_damage",
                     "house_damage", "casualties", "other"}


DEMO_NOTE = "Stored as a real product, separate from the simulated series used by the demonstration."


@dataclass
class ValidationResult:
    rows_total: int
    accepted: pd.Series  # bool mask
    issues: list[dict] = field(default_factory=list)
    suspect: pd.Series | None = None

    def add(self, rows, column: str | None, kind: str, message: str, severity: str = "error"):
        for r in (rows if hasattr(rows, "__iter__") else [rows]):
            self.issues.append({"row": int(r) + 2, "column": column, "issue": kind, "message": message, "severity": severity})
            if severity == "error":
                self.accepted.loc[r] = False
            elif self.suspect is not None:
                self.suspect.loc[r] = True

    @property
    def counts(self) -> dict:
        out: dict[str, int] = {}
        for i in self.issues:
            out[i["issue"]] = out.get(i["issue"], 0) + 1
        return out


def detect_format(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    return {".csv": "csv", ".json": "json", ".geojson": "geojson", ".nc": "netcdf", ".nc4": "netcdf",
            ".tif": "geotiff", ".tiff": "geotiff"}.get(ext, "unknown")


def read_table(content: bytes, fmt: str) -> pd.DataFrame:
    if fmt == "csv":
        df = pd.read_csv(io.BytesIO(content), dtype=str, keep_default_na=False, na_values=["", "NA", "NaN", "null", "NULL"])
    elif fmt == "json":
        data = json.loads(content)
        if isinstance(data, dict):
            data = data.get("records") or data.get("data") or data.get("items") or []
        df = pd.DataFrame(data).astype(object)
    elif fmt == "geojson":
        data = json.loads(content)
        rows = []
        for f in data.get("features", []):
            props = dict(f.get("properties") or {})
            g = f.get("geometry") or {}
            if g.get("type") == "Point":
                props.setdefault("longitude", g["coordinates"][0])
                props.setdefault("latitude", g["coordinates"][1])
            rows.append(props)
        df = pd.DataFrame(rows).astype(object)
    else:
        raise ValueError(f"Unsupported tabular format: {fmt}")
    df.columns = [ALIASES.get(str(c).strip().lower(), str(c).strip().lower()) for c in df.columns]
    return df


def _num(df: pd.DataFrame, col: str, v: ValidationResult) -> pd.Series:
    raw = df[col]
    missing = raw.isna() | (raw.astype(str).str.strip() == "")
    vals = pd.to_numeric(raw, errors="coerce")
    if missing.any():
        v.add(df.index[missing], col, "missing_value", f"{col} is missing")
    bad = vals.isna() & ~missing
    if bad.any():
        v.add(df.index[bad], col, "invalid_number", f"{col} is not a number")
    return vals


def _time(df: pd.DataFrame, col: str, v: ValidationResult, now: datetime, allow_future: bool = False) -> pd.Series:
    raw = df[col]
    missing = raw.isna() | (raw.astype(str).str.strip() == "")
    t = pd.to_datetime(raw, errors="coerce", utc=True, format="mixed")
    if missing.any():
        v.add(df.index[missing], col, "missing_value", f"{col} is missing")
    bad = t.isna() & ~missing
    if bad.any():
        v.add(df.index[bad], col, "invalid_timestamp", f"{col} could not be parsed as a date/time")
    if not allow_future:
        fut = t > pd.Timestamp(now) + pd.Timedelta(days=1)
        if fut.any():
            v.add(df.index[fut], col, "inconsistent_timestamp", f"{col} is in the future")
    old = t < pd.Timestamp("1950-01-01", tz="UTC")
    if old.any():
        v.add(df.index[old], col, "inconsistent_timestamp", f"{col} is implausibly old")
    return t


def _rain(df: pd.DataFrame, v: ValidationResult) -> pd.Series:
    r = _num(df, "rainfall_mm", v)
    neg = r < 0
    if neg.any():
        v.add(df.index[neg], "rainfall_mm", "invalid_value", "Rainfall cannot be negative")
    hi = r > MAX_DAILY_RAIN
    if hi.any():
        v.add(df.index[hi], "rainfall_mm", "anomalous_value", f"Rainfall above {MAX_DAILY_RAIN:.0f} mm is physically implausible")
    sus = (r > SUSPECT_DAILY_RAIN) & ~hi
    if sus.any():
        v.add(df.index[sus], "rainfall_mm", "suspect_value",
              f"Rainfall above {SUSPECT_DAILY_RAIN:.0f} mm: accepted but flagged for review", "warning")
    return r


def _coords(df: pd.DataFrame, v: ValidationResult, db: Session) -> tuple[pd.Series, pd.Series, pd.Series]:
    lat = _num(df, "latitude", v)
    lon = _num(df, "longitude", v)
    out = ~((lon.between(RWANDA_BBOX[0], RWANDA_BBOX[2])) & (lat.between(RWANDA_BBOX[1], RWANDA_BBOX[3])))
    out &= lat.notna() & lon.notna()
    if out.any():
        swapped = lat.between(RWANDA_BBOX[0], RWANDA_BBOX[2]) & lon.between(RWANDA_BBOX[1], RWANDA_BBOX[3])
        for idx in df.index[out]:
            msg = "Coordinates outside Rwanda" + (" (latitude and longitude look swapped)" if swapped.loc[idx] else "")
            v.add([idx], "latitude/longitude", "invalid_coordinates", msg)
    sector = pd.Series([None] * len(df), index=df.index, dtype=object)
    ok = lat.notna() & lon.notna() & ~out
    if ok.any():
        found = points_to_sectors(db, lon[ok].tolist(), lat[ok].tolist())
        sector.loc[df.index[ok]] = found
        nf = ok & sector.isna()
        if nf.any():
            v.add(df.index[nf], "latitude/longitude", "invalid_coordinates", "Point is not inside any Rwandan sector")
    return lat, lon, sector


def points_to_sectors(db: Session, lons: list[float], lats: list[float]) -> list[int | None]:
    rows = db.execute(text(
        "SELECT t.i, g.area_id FROM unnest(CAST(:lons AS float8[]), CAST(:lats AS float8[])) WITH ORDINALITY AS t(lon, lat, i) "
        "LEFT JOIN geographic_areas g ON g.administrative_level = 'sector' "
        "AND ST_Contains(g.geometry, ST_SetSRID(ST_MakePoint(t.lon, t.lat), 4326))"
    ), {"lons": lons, "lats": lats}).all()
    m = {int(i): a for i, a in rows}
    return [m.get(k + 1) for k in range(len(lons))]


def _area_codes(df: pd.DataFrame, v: ValidationResult, db: Session) -> pd.Series:
    codes = dict(db.execute(text("SELECT code, area_id FROM geographic_areas WHERE administrative_level='sector'")).all())
    raw = df["area_code"].astype(str).str.strip()
    ids = raw.map(codes)
    missing = df["area_code"].isna() | (raw == "")
    if missing.any():
        v.add(df.index[missing], "area_code", "missing_value", "area_code is missing")
    unknown = ids.isna() & ~missing
    if unknown.any():
        v.add(df.index[unknown], "area_code", "unknown_area", "area_code does not match a sector code")
    return ids


def _dupes(df: pd.DataFrame, keys: list[str], v: ValidationResult):
    d = df.duplicated(subset=keys, keep="first")
    if d.any():
        v.add(df.index[d], ",".join(keys), "duplicate_record", "Duplicate of an earlier row (same " + ", ".join(keys) + ")")


def validate(df: pd.DataFrame, import_type: str, db: Session, now: datetime) -> tuple[ValidationResult, pd.DataFrame]:
    schema = SCHEMAS[import_type]
    v = ValidationResult(rows_total=len(df), accepted=pd.Series(True, index=df.index), suspect=pd.Series(False, index=df.index))
    missing_cols = [c for c in schema["required"] if c not in df.columns]
    if missing_cols:
        raise ValueError(f"Missing required column(s): {', '.join(missing_cols)}. Found: {', '.join(df.columns)}")
    out = pd.DataFrame(index=df.index)

    if import_type == "station_observations":
        out["station_id"] = df.station_id.astype(str).str.strip()
        out["station_name"] = df.get("station_name", out.station_id)
        out["lat"], out["lon"], out["sector_id"] = _coords(df, v, db)
        out["time"] = _time(df, "observation_time", v, now)
        out["rainfall_mm"] = _rain(df, v)
        for c in ("temperature", "humidity"):
            out[c] = pd.to_numeric(df[c], errors="coerce") if c in df.columns else np.nan
        bad_t = out.temperature.notna() & ~out.temperature.between(-5, 45)
        if bad_t.any():
            v.add(df.index[bad_t], "temperature", "invalid_value", "Temperature outside -5..45 °C")
        bad_h = out.humidity.notna() & ~out.humidity.between(0, 100)
        if bad_h.any():
            v.add(df.index[bad_h], "humidity", "invalid_value", "Humidity outside 0..100 %")
        _dupes(pd.DataFrame({"station_id": out.station_id, "time": out.time}), ["station_id", "time"], v)
        # statistical anomaly: far above the other stations on the same day
        day = out.time.dt.date
        med = out.groupby(day).rainfall_mm.transform("median")
        q90 = out.groupby(day).rainfall_mm.transform(lambda s: s.quantile(0.9))
        n = out.groupby(day).rainfall_mm.transform("count")
        iso = (n >= 5) & (out.rainfall_mm > 60) & (out.rainfall_mm > 4 * q90.clip(lower=5)) & (med < 5)
        if iso.any():
            v.add(df.index[iso], "rainfall_mm", "anomalous_value",
                  "Isolated extreme value: much higher than all other stations on the same day", "warning")

    elif import_type == "area_rainfall":
        out["area_id"] = _area_codes(df, v, db)
        out["date"] = _time(df, "date", v, now).dt.date
        out["rainfall_mm"] = _rain(df, v)
        _dupes(pd.DataFrame({"a": out.area_id, "d": out.date}), ["a", "d"], v)

    elif import_type == "forecasts":
        out["area_id"] = _area_codes(df, v, db)
        out["issue_time"] = _time(df, "issue_time", v, now)
        out["valid_start"] = _time(df, "valid_start", v, now, allow_future=True)
        out["valid_end"] = _time(df, "valid_end", v, now, allow_future=True)
        r = _num(df, "rainfall_mm", v)
        neg = r < 0
        if neg.any():
            v.add(df.index[neg], "rainfall_mm", "invalid_value", "Rainfall cannot be negative")
        out["rainfall_mm"] = r
        order = out.valid_end <= out.valid_start
        if order.any():
            v.add(df.index[order], "valid_end", "inconsistent_timestamp", "valid_end must be after valid_start")
        early = out.valid_start < out.issue_time - pd.Timedelta(hours=1)
        if early.any():
            v.add(df.index[early], "valid_start", "inconsistent_timestamp", "Forecast period starts before it was issued")
        out["horizon"] = ((out.valid_end - out.valid_start).dt.total_seconds() / 3600).round()
        _dupes(pd.DataFrame({"a": out.area_id, "i": out.issue_time, "s": out.valid_start, "e": out.valid_end}),
               ["a", "i", "s", "e"], v)

    elif import_type == "impact_reports":
        out["time"] = _time(df, "event_time", v, now)
        cat = df.impact_category.astype(str).str.strip().str.lower().str.replace(" ", "_")
        bad = ~cat.isin(IMPACT_CATEGORIES)
        if bad.any():
            v.add(df.index[bad], "impact_category", "invalid_value",
                  "impact_category must be one of: " + ", ".join(sorted(IMPACT_CATEGORIES)))
        out["impact_category"] = cat
        has_code = "area_code" in df.columns and df.area_code.notna().any()
        if has_code:
            out["area_id"] = _area_codes(df.assign(area_code=df.area_code.fillna("")), v, db)
            out["lat"] = out["lon"] = np.nan
        elif {"latitude", "longitude"} <= set(df.columns):
            out["lat"], out["lon"], out["area_id"] = _coords(df, v, db)
        else:
            raise ValueError("Impact reports need either area_code or latitude + longitude")
        out["description"] = df.get("description")
        out["severity"] = df.get("severity")
        vs = df.get("verification_status")
        out["verification_status"] = vs.fillna("unverified") if vs is not None else "unverified"
    return v, out


# ------------------------------------------------------------------------ storing


def _upsert_area_rainfall(db: Session, rows: pd.DataFrame, data_kind: str, source: str, dataset_id: int | None,
                          import_id: int):
    """Write daily sector rainfall. Observed values are also kept per product, and in demo mode *only* there:
    the operational series is simulated and must not become a mix of real and synthetic days."""
    if rows.empty:
        return
    if data_kind == "observed":
        from .climate import store_product

        product = "meteo_rwanda" if "meteo rwanda" in source.lower() else "imported"
        store_product(db, product, rows.assign(
            stage="final", quality_status=rows.get("quality_status", pd.Series("valid", index=rows.index))),
            dataset_id, import_id)
        if get_settings().demo_mode:
            return
    db.execute(text(
        "INSERT INTO area_rainfall_daily (area_id, date, rainfall_mm, data_kind, source, quality_status, dataset_id, import_id) "
        "SELECT * FROM unnest(CAST(:a AS int[]), CAST(:d AS date[]), CAST(:r AS float8[]), CAST(:k AS text[]), "
        "CAST(:s AS text[]), CAST(:q AS text[]), CAST(:ds AS int[]), CAST(:im AS int[])) "
        "ON CONFLICT (area_id, date) DO UPDATE SET rainfall_mm = EXCLUDED.rainfall_mm, data_kind = EXCLUDED.data_kind, "
        "source = EXCLUDED.source, quality_status = EXCLUDED.quality_status, dataset_id = EXCLUDED.dataset_id, "
        "import_id = EXCLUDED.import_id"
    ), {
        "a": rows.area_id.astype(int).tolist(), "d": list(rows.date), "r": rows.rainfall_mm.astype(float).tolist(),
        "k": [data_kind] * len(rows), "s": [source] * len(rows),
        "q": rows.get("quality_status", pd.Series(["valid"] * len(rows))).tolist(),
        "ds": [dataset_id] * len(rows), "im": [import_id] * len(rows),
    })


def station_daily_means(out: pd.DataFrame) -> pd.DataFrame:
    """Daily total of each station first, then the mean across the stations of a sector."""
    local = out.assign(date=out.time.dt.tz_convert("Africa/Kigali").dt.date)
    return local.groupby(["sector_id", "date", "station_id"]).rainfall_mm.sum().groupby(level=[0, 1]).mean() \
        .reset_index().rename(columns={"sector_id": "area_id"})


def store(db: Session, import_type: str, out: pd.DataFrame, suspect: pd.Series, imp: DataImport, ds: Dataset) -> dict:
    kind, source = ds.data_kind, ds.source
    summary: dict = {}
    if import_type == "station_observations":
        stations = out.groupby("station_id").agg(name=("station_name", "first"), lat=("lat", "first"),
                                                 lon=("lon", "first"), sector=("sector_id", "first")).reset_index()
        for s in stations.itertuples():
            db.execute(text(
                "INSERT INTO weather_stations (code, name, location, area_id, data_kind, dataset_id) "
                "VALUES (:c, :n, ST_SetSRID(ST_MakePoint(:lon, :lat), 4326), :a, :k, :ds) ON CONFLICT (code) DO NOTHING"
            ), {"c": s.station_id, "n": str(s.name), "lon": s.lon, "lat": s.lat, "a": s.sector, "k": kind, "ds": ds.dataset_id})
        sid = dict(db.execute(text("SELECT code, station_id FROM weather_stations WHERE code = ANY(:c)"),
                              {"c": stations.station_id.tolist()}).all())
        res = db.execute(text(
            "INSERT INTO weather_observations (station_id, location, observation_time, rainfall_amount, temperature, humidity, "
            "data_source, data_kind, quality_status, dataset_id, import_id) "
            "SELECT t.s, ST_SetSRID(ST_MakePoint(t.lon, t.lat), 4326), t.t, t.r, t.te, t.h, :src, :k, t.q, :ds, :im "
            "FROM unnest(CAST(:s AS int[]), CAST(:lon AS float8[]), CAST(:lat AS float8[]), CAST(:t AS timestamptz[]), "
            "CAST(:r AS float8[]), CAST(:te AS float8[]), CAST(:h AS float8[]), CAST(:q AS text[])) AS t(s, lon, lat, t, r, te, h, q) "
            "ON CONFLICT ON CONSTRAINT uq_obs_station_time DO NOTHING"
        ), {
            "s": out.station_id.map(sid).astype(int).tolist(), "lon": out.lon.tolist(), "lat": out.lat.tolist(),
            "t": [t.to_pydatetime() for t in out.time], "r": out.rainfall_mm.tolist(),
            "te": [None if pd.isna(x) else float(x) for x in out.temperature],
            "h": [None if pd.isna(x) else float(x) for x in out.humidity],
            "q": ["suspect" if s else "valid" for s in suspect.loc[out.index]], "src": source, "k": kind,
            "ds": ds.dataset_id, "im": imp.import_id,
        })
        summary["observations_inserted"] = res.rowcount
        summary["already_present"] = len(out) - res.rowcount
        # daily station totals -> areal rainfall for the sector containing each station (mean of its stations)
        daily = station_daily_means(out)
        _upsert_area_rainfall(db, daily, kind, f"{source} (station daily totals)", ds.dataset_id, imp.import_id)
        summary["stations"] = len(stations)
        summary["sector_days_updated"] = len(daily)
        if kind == "observed" and get_settings().demo_mode:
            summary["note"] = DEMO_NOTE
    elif import_type == "area_rainfall":
        rows = out.assign(quality_status=["suspect" if s else "valid" for s in suspect.loc[out.index]])
        _upsert_area_rainfall(db, rows, kind, source, ds.dataset_id, imp.import_id)
        summary["sector_days_updated"] = len(rows)
        if kind == "observed" and get_settings().demo_mode:
            summary["note"] = DEMO_NOTE
    elif import_type == "forecasts":
        db.execute(text(
            "INSERT INTO weather_forecasts (area_id, issue_time, valid_start, valid_end, forecast_horizon, rainfall_estimate, "
            "forecast_source, data_kind, dataset_id, import_id) "
            "SELECT a, i, s, e, h, r, :src, :k, :ds, :im FROM unnest(CAST(:a AS int[]), CAST(:i AS timestamptz[]), "
            "CAST(:s AS timestamptz[]), CAST(:e AS timestamptz[]), CAST(:h AS int[]), CAST(:r AS float8[])) AS t(a, i, s, e, h, r) "
            "ON CONFLICT ON CONSTRAINT uq_forecast DO UPDATE SET rainfall_estimate = EXCLUDED.rainfall_estimate, "
            "import_id = EXCLUDED.import_id"
        ), {
            "a": out.area_id.astype(int).tolist(), "i": [t.to_pydatetime() for t in out.issue_time],
            "s": [t.to_pydatetime() for t in out.valid_start], "e": [t.to_pydatetime() for t in out.valid_end],
            "h": out.horizon.astype(int).tolist(), "r": out.rainfall_mm.astype(float).tolist(),
            "src": source, "k": "forecast" if kind == "observed" else kind, "ds": ds.dataset_id, "im": imp.import_id,
        })
        summary["forecasts_stored"] = len(out)
        summary["horizons_hours"] = sorted(out.horizon.astype(int).unique().tolist())
        if 72 not in summary["horizons_hours"]:
            summary["note"] = "Risk assessments use 72 h accumulations; other horizons are stored but not yet used."
    elif import_type == "impact_reports":
        for r in out.itertuples():
            db.execute(text(
                "INSERT INTO impact_reports (area_id, event_time, impact_category, description, severity, verification_status, "
                "data_source, data_kind, location, dataset_id, import_id) VALUES (:a, :t, :c, :d, :s, :v, :src, :k, "
                "CASE WHEN CAST(:lon AS float8) IS NULL THEN NULL ELSE ST_SetSRID(ST_MakePoint(:lon, :lat), 4326) END, :ds, :im)"
            ), {"a": None if pd.isna(r.area_id) else int(r.area_id), "t": r.time.to_pydatetime(), "c": r.impact_category,
                "d": None if pd.isna(r.description) else str(r.description),
                "s": None if pd.isna(r.severity) else str(r.severity), "v": str(r.verification_status),
                "src": source, "k": kind if kind != "observed" else "reported",
                "lon": None if pd.isna(r.lon) else float(r.lon), "lat": None if pd.isna(r.lat) else float(r.lat),
                "ds": ds.dataset_id, "im": imp.import_id})
        summary["reports_stored"] = len(out)
    return summary


# ------------------------------------------------------------------ gridded rainfall


DATE_RE = re.compile(r"(\d{4})[._-]?(\d{2})[._-]?(\d{2})")


def read_grid(content: bytes, fmt: str, filename: str, grid_date: date | None) -> list[tuple[date, np.ndarray, object, object]]:
    """Return [(date, 2-D array, affine transform, crs)] from a NetCDF or GeoTIFF rainfall grid."""
    import rasterio
    from rasterio.transform import from_origin

    suffix = ".nc" if fmt == "netcdf" else ".tif"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(content)
        path = tmp.name
    try:
        if fmt == "geotiff":
            d = grid_date
            if d is None:
                m = DATE_RE.search(filename)
                if not m:
                    raise ValueError("Give grid_date or include the date in the filename (e.g. chirps-v2.0.2026.12.01.tif)")
                d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            with rasterio.open(path) as src:
                arr = src.read(1).astype("float64")
                if src.nodata is not None:
                    arr[arr == src.nodata] = np.nan
                return [(d, arr, src.transform, src.crs)]
        import xarray as xr

        ds = xr.open_dataset(path)
        var = next((v for v in ("precip", "precipitation", "rainfall", "rain", "pr", "tp") if v in ds.data_vars),
                   list(ds.data_vars)[0])
        da = ds[var]
        latn = next(n for n in ("latitude", "lat", "y") if n in da.dims)
        lonn = next(n for n in ("longitude", "lon", "x") if n in da.dims)
        da = da.sel({lonn: slice(28.5, 31.2)})
        lats = da[latn].values
        da = da.sel({latn: slice(-3.2, -0.8)} if lats[0] < lats[-1] else {latn: slice(-0.8, -3.2)})
        if da[latn].values[0] < da[latn].values[-1]:
            da = da.isel({latn: slice(None, None, -1)})
        lat = da[latn].values
        lon = da[lonn].values
        res_x = float(abs(lon[1] - lon[0]))
        res_y = float(abs(lat[1] - lat[0]))
        transform = from_origin(float(lon[0]) - res_x / 2, float(lat[0]) + res_y / 2, res_x, res_y)
        out = []
        times = da["time"].values if "time" in da.dims else [None]
        for i, t in enumerate(times):
            arr = (da.isel(time=i) if t is not None else da).values.astype("float64")
            arr[arr < 0] = np.nan  # CHIRPS uses -9999 for missing
            d = pd.Timestamp(t).date() if t is not None else grid_date
            if d is None:
                raise ValueError("NetCDF file has no time dimension: give grid_date")
            out.append((d, arr, transform, "EPSG:4326"))
        ds.close()
        if fmt == "netcdf" and np.nanmax([np.nanmax(o[1]) for o in out]) < 1.0 and var == "tp":
            out = [(d, a * 1000.0, tr, c) for d, a, tr, c in out]  # ERA5 metres -> mm
        return out
    finally:
        Path(path).unlink(missing_ok=True)


def grid_to_sectors(db: Session, grids, ds: Dataset, imp: DataImport) -> tuple[dict, list[dict]]:
    import geopandas as gpd
    from rasterstats import zonal_stats

    sectors = gpd.GeoDataFrame.from_postgis(
        text("SELECT area_id, geometry FROM geographic_areas WHERE administrative_level='sector' ORDER BY area_id"),
        db.connection(), geom_col="geometry",
    )
    rows, issues = [], []
    for d, arr, transform, crs in grids:
        if crs is not None and str(crs).upper() not in ("EPSG:4326", "OGC:CRS84"):
            sec = sectors.to_crs(crs)
        else:
            sec = sectors
        zs = zonal_stats(sec, arr, affine=transform, stats=["mean", "count"], nodata=np.nan, all_touched=True)
        for aid, z in zip(sectors.area_id, zs):
            if z["mean"] is None or z["count"] == 0:
                issues.append({"row": None, "column": str(d), "issue": "missing_value",
                               "message": f"No valid grid cells for sector {aid} on {d}", "severity": "warning"})
                continue
            m = float(z["mean"])
            q = "valid"
            if m > MAX_DAILY_RAIN or m < 0:
                issues.append({"row": None, "column": str(d), "issue": "anomalous_value",
                               "message": f"Sector {aid}: {m:.1f} mm rejected", "severity": "error"})
                continue
            if m > SUSPECT_DAILY_RAIN:
                q = "suspect"
            rows.append({"area_id": aid, "date": d, "rainfall_mm": round(m, 2), "quality_status": q})
    df = pd.DataFrame(rows)
    if not df.empty:
        _upsert_area_rainfall(db, df, ds.data_kind, ds.source, ds.dataset_id, imp.import_id)
    return {"days": len(grids), "sector_days_updated": len(df)}, issues


def run_import(db: Session, *, content: bytes, filename: str, import_type: str, dataset: Dataset, user_id: int | None,
               now: datetime, grid_date: date | None = None) -> DataImport:
    fmt = detect_format(filename)
    imp = DataImport(dataset_id=dataset.dataset_id, import_type=import_type, filename=filename, file_format=fmt,
                     status="failed", imported_by=user_id, started_at=datetime.now(timezone.utc))
    db.add(imp)
    db.flush()
    try:
        if import_type not in SCHEMAS:
            raise ValueError(f"Unknown import type {import_type}")
        if fmt not in SCHEMAS[import_type]["formats"]:
            raise ValueError(f"{import_type} accepts {', '.join(sorted(SCHEMAS[import_type]['formats']))}, not {fmt}")
        if import_type == "rainfall_grid":
            grids = read_grid(content, fmt, filename, grid_date)
            summary, issues = grid_to_sectors(db, grids, dataset, imp)
            imp.rows_total = summary["days"] * 416
            imp.rows_accepted = summary["sector_days_updated"]
            imp.rows_rejected = sum(1 for i in issues if i["severity"] == "error")
            imp.issues = issues[:500]
            imp.issue_counts = {**summary}
        else:
            df = read_table(content, fmt)
            if df.empty:
                raise ValueError("The file contains no records")
            v, out = validate(df, import_type, db, now)
            good = out[v.accepted]
            summary = store(db, import_type, good, v.suspect, imp, dataset) if len(good) else {}
            imp.rows_total = v.rows_total
            imp.rows_accepted = int(v.accepted.sum())
            imp.rows_rejected = int((~v.accepted).sum())
            imp.issues = v.issues[:500]
            imp.issue_counts = {**v.counts, "_summary": summary}
        imp.status = "success" if imp.rows_rejected == 0 else ("partial" if imp.rows_accepted else "failed")
        if imp.rows_accepted:
            _extend_coverage(db, dataset)
    except Exception as e:  # recorded (NFR-004/005), never silently dropped
        db.rollback()
        imp = DataImport(dataset_id=dataset.dataset_id, import_type=import_type, filename=filename, file_format=fmt,
                         status="failed", imported_by=user_id, started_at=imp.started_at, error_message=str(e)[:2000])
        db.add(imp)
    imp.finished_at = datetime.now(timezone.utc)
    db.commit()
    return imp


def _extend_coverage(db: Session, ds: Dataset):
    r = db.execute(text(
        "SELECT min(d), max(d) FROM (SELECT date AS d FROM area_rainfall_daily WHERE dataset_id = :i "
        "UNION ALL SELECT date FROM rainfall_products WHERE dataset_id = :i "
        "UNION ALL SELECT (issue_time AT TIME ZONE 'UTC')::date FROM weather_forecasts WHERE dataset_id = :i "
        "UNION ALL SELECT (event_time AT TIME ZONE 'UTC')::date FROM impact_reports WHERE dataset_id = :i) x"
    ), {"i": ds.dataset_id}).first()
    if r and r[0]:
        ds.temporal_coverage_start, ds.temporal_coverage_end = r[0], r[1]
