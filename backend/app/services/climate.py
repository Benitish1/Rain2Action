"""Real climate data: automated CHIRPS v3 ingestion, a Meteo Rwanda station feed, validation and freshness.

CHIRPS v3 (UCSB Climate Hazards Center) is published as global daily GeoTIFFs. Only the window over Rwanda
is read, through HTTP range requests, so nothing large is downloaded or kept on disk.

Meteo Rwanda has no public API that we know of: station data are obtained by request and imported as CSV, or
pulled from ``R2A_METEO_RWANDA_URL`` if the institution provides a feed in the documented station format.

Products are stored in ``rainfall_products``. They reach the operational series (``area_rainfall_daily``) only
through ``promote``, which refuses to run in demo mode, so real and simulated rainfall never mix.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import DataImport, DataSource, Dataset
from .ingestion import MAX_DAILY_RAIN, SUSPECT_DAILY_RAIN, run_import

CHIRPS_BASE = "https://data.chc.ucsb.edu/products/CHIRPS/v3.0/daily"
WINDOW = (28.5, -3.2, 31.2, -0.8)
FETCH_WORKERS = 6  # polite to a free public server
SYNC_LOCK = 7_260_001  # Postgres advisory lock: one sync at a time across processes

SOURCES = {
    "chirps_v3": {
        "label": "CHIRPS v3 daily rainfall", "provider": "UCSB Climate Hazards Center", "type": "automatic",
        "fresh_days": 8, "stale_days": 15,
        "note": "Satellite and gauge blend on a 0.05° grid. Preliminary days arrive after about 5 days and are "
                "replaced by final values the following month. Daily values are split from 5-day totals, so the timing "
                "within a 5-day period is approximate.",
        "dataset": dict(
            name="CHIRPS v3 daily rainfall (sector means)", category="rainfall", data_kind="observed",
            source="Climate Hazards Center, UC Santa Barbara: CHIRPS v3.0", source_url="https://www.chc.ucsb.edu/data/chirps3",
            license="Open data: cite the Climate Hazards Center", spatial_coverage="Rwanda, 416 sectors",
            spatial_resolution="0.05° grid averaged per sector", temporal_resolution="Daily",
            description="Satellite rainfall estimate blended with gauges, not a direct gauge measurement.",
            suitable_for_training=True, training_notes="Preliminary days are provisional; prefer final values."),
    },
    "meteo_rwanda": {
        "label": "Meteo Rwanda station observations", "provider": "Meteo Rwanda", "type": "feed or file import",
        "fresh_days": 2, "stale_days": 4,
        "note": "Imported from files supplied by Meteo Rwanda, or from a feed when one is configured.",
        "dataset": dict(
            name="Meteo Rwanda station observations", category="rainfall", data_kind="observed", source="Meteo Rwanda",
            source_url="https://www.meteorwanda.gov.rw", license="By agreement with Meteo Rwanda",
            spatial_coverage="Rwanda", spatial_resolution="Weather stations", temporal_resolution="Sub-daily or daily",
            description="Station observations supplied by Meteo Rwanda.", suitable_for_training=True),
    },
}
PRIORITY = ["meteo_rwanda", "imported", "chirps_v3"]  # gauges win over satellite estimates


class SyncBusy(RuntimeError):
    pass


def source_state(db: Session, key: str) -> DataSource:
    s = db.get(DataSource, key)
    if s is None:
        s = DataSource(source_key=key, enabled=True, consecutive_failures=0)
        db.add(s)
        db.flush()
    return s


def dataset_for(db: Session, key: str) -> Dataset:
    spec = SOURCES[key]["dataset"]
    ds = db.scalar(select(Dataset).where(Dataset.name == spec["name"]))
    if ds is None:
        ds = Dataset(**spec, collected_at=datetime.now(timezone.utc).date())
        db.add(ds)
        db.flush()
    return ds


# --------------------------------------------------------------------------------- CHIRPS


def chirps_urls(d: date) -> list[tuple[str, str]]:
    """(stage, url), best first."""
    s = f"{d:%Y.%m.%d}"
    return [("final", f"{CHIRPS_BASE}/final/sat/{d.year}/chirps-v3.0.sat.{s}.tif"),
            ("preliminary", f"{CHIRPS_BASE}/prelim/sat/{d.year}/chirps-v3.0.prelim.{s}.tif")]


_local = threading.local()


def _get_range(url: str, start: int, end: int | None) -> tuple[bytes, int] | None:
    """(bytes, full file size) for one byte range, or None on 404. Keep-alive session per thread, with retries."""
    import requests

    if not hasattr(_local, "session"):
        _local.session = requests.Session()
    for attempt in range(4):
        try:
            r = _local.session.get(url, headers={"Range": f"bytes={start}-{'' if end is None else end}"}, timeout=40)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            if r.status_code != 206:
                raise requests.HTTPError("The server ignored the byte range")
            size = int(r.headers["Content-Range"].rsplit("/", 1)[1])
            if len(r.content) != (size - 1 if end is None else end) - start + 1:
                raise requests.ConnectionError("Truncated response")
            return r.content, size
        except requests.RequestException:
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)


def fetch_chirps_day(d: date) -> tuple[str, np.ndarray, object] | None:
    """Rwanda window for one day, or None when the day is not published. Network failures raise.

    Three small requests instead of a 15 MB download: the pointer to the TIFF directory, the directory
    (stored at the end of the file), then only the compressed strips that cover Rwanda.
    """
    from rasterio.io import MemoryFile
    from rasterio.windows import from_bounds

    for stage, url in chirps_urls(d):
        got = _get_range(url, 0, 7)
        if got is None:
            continue
        head, size = got
        if head[:4] != b"II*\x00":
            raise RuntimeError(f"Unexpected file format at {url}")
        directory = max(8, int.from_bytes(head[4:8], "little") - 65_536)
        buf = bytearray(size)  # same layout as the original file, with the unread parts left empty
        buf[:8] = head
        buf[directory:] = _get_range(url, directory, None)[0]
        with MemoryFile(bytes(buf)) as mem, mem.open() as src:
            w = from_bounds(*WINDOW, transform=src.transform).round_offsets().round_lengths()
            per_strip = src.block_shapes[0][0]
            strips = range(w.row_off // per_strip, (w.row_off + w.height - 1) // per_strip + 1)
            loc = [(int(src.get_tag_item(f"BLOCK_OFFSET_0_{i}", "TIFF", bidx=1)),
                    int(src.get_tag_item(f"BLOCK_SIZE_0_{i}", "TIFF", bidx=1))) for i in strips]
        lo, hi = min(o for o, _ in loc), max(o + n for o, n in loc)
        buf[lo:hi] = _get_range(url, lo, hi - 1)[0]
        with MemoryFile(bytes(buf)) as mem, mem.open() as src:
            arr = src.read(1, window=w).astype("float64")
            arr[(arr < 0) | ~np.isfinite(arr)] = np.nan  # -9999 marks missing
            return stage, arr, src.window_transform(w)
    return None


def sector_weights(db: Session, shape, transform) -> tuple[np.ndarray, np.ndarray]:
    """Sector x cell overlap weights. Computed once per sync, so each day is one matrix product."""
    import geopandas as gpd
    from shapely import STRtree, area, box, intersection

    sec = gpd.GeoDataFrame.from_postgis(
        text("SELECT area_id, geometry FROM geographic_areas WHERE administrative_level='sector' ORDER BY area_id"),
        db.connection(), geom_col="geometry")
    h, w = shape
    cols, rows = np.meshgrid(np.arange(w), np.arange(h))
    x0, y0 = transform.c + cols.ravel() * transform.a, transform.f + rows.ravel() * transform.e
    cells = box(x0, y0 + transform.e, x0 + transform.a, y0)
    geoms = np.array(sec.geometry.make_valid().values)
    si, ci = STRtree(cells).query(geoms, predicate="intersects")
    W = np.zeros((len(geoms), h * w))
    W[si, ci] = area(intersection(geoms[si], cells[ci]))
    return sec.area_id.to_numpy(), W


def sector_means(W: np.ndarray, arr: np.ndarray) -> np.ndarray:
    """Area-weighted mean per sector; missing when valid cells cover under half of the sector."""
    v = arr.ravel()
    ok = np.isfinite(v)
    cover = W[:, ok].sum(axis=1)
    total = W.sum(axis=1)
    out = np.full(len(W), np.nan)
    good = cover > 0.5 * total
    out[good] = (W[:, ok] @ v[ok])[good] / cover[good]
    return out


def _wanted_days(db: Session, start: date, end: date) -> list[date]:
    """Days not yet stored as final."""
    have = set(db.scalars(text(
        "SELECT date FROM rainfall_products WHERE product='chirps_v3' AND stage='final' AND date BETWEEN :s AND :e "
        "GROUP BY date"), {"s": start, "e": end}))
    return [d for i in range((end - start).days + 1) if (d := start + timedelta(days=i)) not in have]


def store_product(db: Session, product: str, rows: pd.DataFrame, dataset_id: int, import_id: int) -> None:
    if rows.empty:
        return
    db.execute(text(
        "INSERT INTO rainfall_products (product, area_id, date, rainfall_mm, stage, quality_status, dataset_id, import_id) "
        "SELECT :p, a, d, r, s, q, :ds, :im FROM unnest(CAST(:a AS int[]), CAST(:d AS date[]), CAST(:r AS float8[]), "
        "CAST(:s AS text[]), CAST(:q AS text[])) AS t(a, d, r, s, q) "
        "ON CONFLICT (product, area_id, date) DO UPDATE SET rainfall_mm = EXCLUDED.rainfall_mm, stage = EXCLUDED.stage, "
        "quality_status = EXCLUDED.quality_status, import_id = EXCLUDED.import_id "
        "WHERE NOT (rainfall_products.stage = 'final' AND EXCLUDED.stage = 'preliminary')"
    ), {"p": product, "a": rows.area_id.astype(int).tolist(), "d": list(rows.date), "r": rows.rainfall_mm.astype(float).tolist(),
        "s": rows.stage.tolist(), "q": rows.quality_status.tolist(), "ds": dataset_id, "im": import_id})


def validate_day(ids: np.ndarray, means: np.ndarray, d: date, stage: str) -> tuple[pd.DataFrame, list[dict]]:
    issues = []
    missing = ~np.isfinite(means)
    if missing.any():
        issues.append({"row": None, "column": str(d), "issue": "missing_value", "severity": "warning",
                       "message": f"{int(missing.sum())} sector(s) without enough valid grid cells"})
    bad = ~missing & (means > MAX_DAILY_RAIN)
    if bad.any():
        issues.append({"row": None, "column": str(d), "issue": "anomalous_value", "severity": "error",
                       "message": f"{int(bad.sum())} sector value(s) above {MAX_DAILY_RAIN:.0f} mm rejected"})
    ok = ~missing & ~bad
    df = pd.DataFrame({"area_id": ids[ok], "date": d, "rainfall_mm": means[ok].round(2), "stage": stage})
    df["quality_status"] = np.where(df.rainfall_mm > SUSPECT_DAILY_RAIN, "suspect", "valid")
    return df, issues


def sync_chirps(db: Session, start: date | None = None, end: date | None = None, user_id: int | None = None) -> DataImport:
    """Fetch every missing or still-preliminary day in the range. Each batch commits, so an interrupted
    backfill resumes where it stopped."""
    end = end or datetime.now(timezone.utc).date()
    start = start or end - timedelta(days=75)  # long enough for preliminary days to be replaced by final ones
    if start > end:
        raise ValueError("The start date must not be after the end date")
    if start < date(1998, 1, 1):
        raise ValueError("CHIRPS v3 daily data start in 1998")
    state = source_state(db, "chirps_v3")
    ds = dataset_for(db, "chirps_v3")
    state.last_attempt_at = datetime.now(timezone.utc)
    imp = DataImport(dataset_id=ds.dataset_id, import_type="chirps_sync", filename=f"CHIRPS v3 {start} to {end}",
                     file_format="geotiff", status="running", imported_by=user_id)
    db.add(imp)
    db.commit()
    issues: list[dict] = []
    failures, stored, unavailable = 0, 0, 0
    stages = {"final": 0, "preliminary": 0}
    ids = W = None
    try:
        days = _wanted_days(db, start, end)
        with ThreadPoolExecutor(FETCH_WORKERS) as pool:
            for i in range(0, len(days), 30):
                batch = days[i:i + 30]
                frames = []
                for d, fut in [(d, pool.submit(fetch_chirps_day, d)) for d in batch]:
                    try:
                        got = fut.result()
                    except Exception as e:
                        failures += 1
                        issues.append({"row": None, "column": str(d), "issue": "download_failed", "severity": "error",
                                       "message": str(e)[:200]})
                        continue
                    if got is None:
                        unavailable += 1
                        continue
                    stage, arr, tr = got
                    if W is None:
                        ids, W = sector_weights(db, arr.shape, tr)
                    df, iss = validate_day(ids, sector_means(W, arr), d, stage)
                    issues += iss
                    stages[stage] += 1
                    frames.append(df)
                if frames:
                    rows = pd.concat(frames, ignore_index=True)
                    store_product(db, "chirps_v3", rows, ds.dataset_id, imp.import_id)
                    stored += len(rows)
                imp.rows_accepted = stored
                db.commit()
                if failures >= 10 and stored == 0:
                    raise RuntimeError(f"CHIRPS server is not answering: {issues[-1]['message']}")
        imp.status = "partial" if failures and stored else ("failed" if failures else "success")
        if imp.status == "failed":
            imp.error_message = issues[-1]["message"]
        _coverage(db, "chirps_v3", ds)
    except Exception as e:
        db.rollback()
        imp.status, imp.error_message = "failed", str(e)[:2000]
    n = len(ids) if ids is not None else 416
    imp.rows_rejected = failures * n
    imp.rows_total = stored + imp.rows_rejected
    imp.issues = issues[:500]
    imp.issue_counts = {"_summary": {**{f"{k}_days": v for k, v in stages.items()}, "not_yet_published": unavailable,
                                     "failed_days": failures}}
    imp.finished_at = datetime.now(timezone.utc)
    _record(state, imp)
    db.commit()
    return imp


def _record(state: DataSource, imp: DataImport) -> None:
    if imp.status == "failed":
        state.consecutive_failures = (state.consecutive_failures or 0) + 1
        state.last_error = imp.error_message
    else:
        state.last_success_at, state.last_error, state.consecutive_failures = imp.finished_at, None, 0


def _coverage(db: Session, product: str, ds: Dataset) -> None:
    lo, hi = db.execute(text("SELECT min(date), max(date) FROM rainfall_products WHERE product=:p"), {"p": product}).one()
    ds.temporal_coverage_start, ds.temporal_coverage_end = lo, hi


# --------------------------------------------------------------------------- Meteo Rwanda


def sync_meteo_rwanda(db: Session, user_id: int | None = None) -> DataImport:
    """Pull the configured station feed (CSV or JSON, documented station_observations columns)."""
    import requests

    s = get_settings()
    if not s.meteo_rwanda_url:
        raise ValueError("No Meteo Rwanda feed is configured (R2A_METEO_RWANDA_URL). Import the station file instead.")
    state = source_state(db, "meteo_rwanda")
    ds = dataset_for(db, "meteo_rwanda")
    state.last_attempt_at = datetime.now(timezone.utc)
    db.commit()
    headers = {"Authorization": f"Bearer {s.meteo_rwanda_token}"} if s.meteo_rwanda_token else {}
    try:
        r = requests.get(s.meteo_rwanda_url, headers=headers, timeout=60)
        r.raise_for_status()
        name = "meteo_rwanda_feed." + ("json" if "json" in r.headers.get("content-type", "") else "csv")
        imp = run_import(db, content=r.content, filename=name, import_type="station_observations", dataset=ds,
                         user_id=user_id, now=datetime.now(timezone.utc))
    except requests.RequestException as e:
        # str(e) can hold the feed URL with credentials in its query string: record only the error type
        imp = DataImport(dataset_id=ds.dataset_id, import_type="station_observations", filename="meteo_rwanda_feed",
                         file_format="csv", status="failed", imported_by=user_id,
                         error_message=f"Feed request failed ({type(e).__name__})", finished_at=datetime.now(timezone.utc))
        db.add(imp)
    _record(source_state(db, "meteo_rwanda"), imp)
    db.commit()
    return imp


def run_locked(db: Session, fn, *args, **kw):
    """Run a sync while holding the advisory lock, on its own connection so commits do not release it."""
    bind = db.get_bind()
    with bind.connect() as c:
        if not c.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": SYNC_LOCK}).scalar():
            raise SyncBusy("A climate data sync is already running")
        try:
            return fn(db, *args, **kw)
        finally:
            c.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": SYNC_LOCK})


def sync_all(db: Session, start: date | None = None, end: date | None = None, user_id: int | None = None) -> list[DataImport]:
    out = []
    if source_state(db, "chirps_v3").enabled:
        out.append(sync_chirps(db, start, end, user_id))
    if get_settings().meteo_rwanda_url and source_state(db, "meteo_rwanda").enabled:
        out.append(sync_meteo_rwanda(db, user_id))
    if not get_settings().demo_mode:
        promote(db, start, end)
    return out


# ------------------------------------------------------------------- operational series


def promote(db: Session, start: date | None = None, end: date | None = None) -> int:
    """Copy real products into the operational series, best source last so it wins."""
    if get_settings().demo_mode:
        raise PermissionError("The operational series is simulated in demo mode; real products are kept separate from it.")
    n = 0
    for product in reversed(PRIORITY):
        lower = PRIORITY[PRIORITY.index(product) + 1:]
        n += db.execute(text(
            "INSERT INTO area_rainfall_daily (area_id, date, rainfall_mm, data_kind, source, quality_status, dataset_id, import_id) "
            "SELECT p.area_id, p.date, p.rainfall_mm, 'observed', d.source || ' (' || p.stage || ')', p.quality_status, "
            "p.dataset_id, p.import_id FROM rainfall_products p JOIN datasets d ON d.dataset_id = p.dataset_id "
            "WHERE p.product = :p AND (CAST(:s AS date) IS NULL OR p.date >= :s) AND (CAST(:e AS date) IS NULL OR p.date <= :e) "
            "ON CONFLICT (area_id, date) DO UPDATE SET rainfall_mm = EXCLUDED.rainfall_mm, data_kind = 'observed', "
            "source = EXCLUDED.source, quality_status = EXCLUDED.quality_status, dataset_id = EXCLUDED.dataset_id, "
            "import_id = EXCLUDED.import_id "
            # simulated days are always replaced; a gauge value is never replaced by a satellite estimate
            "WHERE area_rainfall_daily.rainfall_mm IS NULL OR area_rainfall_daily.data_kind = 'simulated' "
            "OR area_rainfall_daily.dataset_id = EXCLUDED.dataset_id "
            "OR area_rainfall_daily.dataset_id IN (SELECT DISTINCT dataset_id FROM rainfall_products WHERE product = ANY(:lower))"
        ), {"p": product, "s": start, "e": end, "lower": lower}).rowcount
    db.commit()
    from .scenarios import _clim

    _clim.clear()  # climatologies cached from the previous series
    return n


# --------------------------------------------------------------------- freshness & checks


def freshness_status(latest: date | None, today: date, fresh_days: int, stale_days: int, failures: int = 0) -> str:
    if latest is None:
        return "no_data"
    age = (today - latest).days
    if age <= fresh_days:
        return "fresh" if failures < 3 else "late"
    return "late" if age <= stale_days else "stale"


def freshness(db: Session) -> list[dict]:
    """Real sources are judged against the real clock, even in demo mode where the platform date is pinned."""
    today = datetime.now(timezone.utc).date()
    settings = get_settings()
    stats = {r.product: r for r in db.execute(text(
        "SELECT product, min(date) AS first, max(date) AS last, max(date) FILTER (WHERE stage='final') AS last_final, "
        "count(*) AS n, count(DISTINCT date) AS days, count(*) FILTER (WHERE quality_status='suspect') AS suspect "
        "FROM rainfall_products GROUP BY product"))}
    out = []
    for key, spec in SOURCES.items():
        st, s = db.get(DataSource, key), stats.get(key)
        days = s.days if s else 0
        span = (s.last - s.first).days + 1 if s else 0
        configured = key != "meteo_rwanda" or bool(settings.meteo_rwanda_url)
        out.append({
            "source_key": key, **{k: spec[k] for k in ("label", "provider", "type", "note", "fresh_days", "stale_days")},
            "enabled": st.enabled if st else True, "feed_configured": configured,
            "status": freshness_status(s.last if s else None, today, spec["fresh_days"], spec["stale_days"],
                                       st.consecutive_failures if st else 0),
            "first_date": s.first if s else None, "latest_date": s.last if s else None,
            "latest_final_date": s.last_final if s else None, "age_days": (today - s.last).days if s else None,
            "records": s.n if s else 0, "days": days, "missing_days": span - days, "suspect_values": s.suspect if s else 0,
            "last_attempt_at": st.last_attempt_at if st else None, "last_success_at": st.last_success_at if st else None,
            "last_error": st.last_error if st else None, "consecutive_failures": st.consecutive_failures if st else 0,
        })
    return out


def agreement(gauge: np.ndarray, sat: np.ndarray, wet_mm: float = 1.0) -> dict:
    """Standard satellite-against-gauge scores on paired daily values."""
    n = len(gauge)
    if n < 30:
        return {"status": "insufficient_pairs", "pairs": n, "needed": 30}
    gw, sw = gauge >= wet_mm, sat >= wet_mm
    hits, miss, fa = int((gw & sw).sum()), int((gw & ~sw).sum()), int((~gw & sw).sum())
    corr = float(np.corrcoef(gauge, sat)[0, 1]) if gauge.std() > 0 and sat.std() > 0 else None
    return {
        "status": "ok", "pairs": n, "bias_mm": round(float((sat - gauge).mean()), 2),
        "mae_mm": round(float(np.abs(sat - gauge).mean()), 2), "rmse_mm": round(float(np.sqrt(((sat - gauge) ** 2).mean())), 2),
        "correlation": None if corr is None else round(corr, 3),
        "wet_day_detection": round(hits / (hits + miss), 3) if hits + miss else None,
        "wet_day_false_alarm": round(fa / (hits + fa), 3) if hits + fa else None,
    }


def compare_sources(db: Session) -> dict:
    """CHIRPS against Meteo Rwanda gauges for the same sector-days, and on the 5-day totals it is built from."""
    df = pd.read_sql(text(
        "SELECT g.area_id, g.date, g.rainfall_mm AS gauge, c.rainfall_mm AS sat FROM rainfall_products g JOIN rainfall_products c "
        "ON c.product='chirps_v3' AND c.area_id=g.area_id AND c.date=g.date WHERE g.product='meteo_rwanda'"), db.connection())
    if df.empty:
        return {"daily": agreement(np.array([]), np.array([])), "five_day": agreement(np.array([]), np.array([]))}
    day = pd.to_datetime(df.date)
    df["pentad"] = day.dt.strftime("%Y-%m-") + np.minimum((day.dt.day - 1) // 5, 5).astype(str)
    g = df.groupby(["area_id", "pentad"]).agg(gauge=("gauge", "sum"), sat=("sat", "sum"), n=("gauge", "size"))
    g = g[g.n >= 5]
    return {"daily": agreement(df.gauge.to_numpy(float), df.sat.to_numpy(float)),
            "five_day": agreement(g.gauge.to_numpy(float), g.sat.to_numpy(float), wet_mm=5.0)}
