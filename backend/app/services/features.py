"""Feature engineering shared by model training and live assessments.

Prediction task (SRS 4.2 Module C, defined explicitly as required):
    For a sector s and an issue date D (end of day), estimate the probability that
    at least one significant rainfall-related impact is reported in s during the
    72-hour window D+1 .. D+3, using only information available on D.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd
from sqlalchemy import text
from sqlalchemy.orm import Session

WINDOW_DAYS = 3

# Model inputs. Each has a physically expected direction (MONOTONE): more rain, steeper
# terrain or more people never lowers the estimated risk. Elevation is left free.
BASE_FEATURES = [
    "forecast_72h_mm",
    "forecast_72h_percentile",
    "observed_7d_mm",
    "observed_30d_mm",
    "elevation_m",
    "slope_deg",
    "steep_area_fraction",
    "log_population_density",
]
# Added in the second model generation. A model records the inputs it was trained on, so older versions keep working.
EXTENDED_FEATURES = [
    *BASE_FEATURES,
    "observed_3d_mm",
    "antecedent_index_mm",
    "rain_on_steep_mm",
    "drainage_density",
    "built_up_fraction",
]
MONOTONE = {"forecast_72h_mm": 1, "forecast_72h_percentile": 1, "observed_7d_mm": 1, "observed_30d_mm": 1,
            "elevation_m": 0, "slope_deg": 1, "steep_area_fraction": 1, "log_population_density": 1,
            "observed_3d_mm": 1, "antecedent_index_mm": 1, "rain_on_steep_mm": 1, "drainage_density": 1,
            "built_up_fraction": 1}
# Inputs that change from day to day: the ones monitored for drift.
RAIN_FEATURES = ["forecast_72h_mm", "observed_7d_mm", "observed_30d_mm", "observed_3d_mm", "antecedent_index_mm"]
API_DECAY = 0.9  # antecedent index: yesterday's rain counts 90% of today's, and so on for 30 days
# Computed and shown for context, not used by the model (collinear with observed_7d_mm).
CONTEXT_FEATURES = ["observed_7d_anomaly_ratio"]

FEATURE_INFO = {
    "forecast_72h_mm": {"label": "Forecast 72 h rainfall", "unit": "mm", "group": "Forecast rainfall"},
    "forecast_72h_percentile": {"label": "Forecast vs local climatology", "unit": "percentile", "group": "Forecast rainfall"},
    "observed_7d_mm": {"label": "Rainfall in past 7 days", "unit": "mm", "group": "Recent rainfall"},
    "observed_30d_mm": {"label": "Rainfall in past 30 days", "unit": "mm", "group": "Recent rainfall"},
    "observed_7d_anomaly_ratio": {"label": "Past 7 days vs normal", "unit": "× normal", "group": "Recent rainfall"},
    "elevation_m": {"label": "Mean elevation", "unit": "m", "group": "Terrain"},
    "slope_deg": {"label": "Mean slope", "unit": "°", "group": "Terrain"},
    "steep_area_fraction": {"label": "Steep terrain (≥15°)", "unit": "% of area", "group": "Terrain"},
    "log_population_density": {"label": "Population density", "unit": "people/km²", "group": "Exposure"},
    "observed_3d_mm": {"label": "Rainfall in past 3 days", "unit": "mm", "group": "Recent rainfall"},
    "antecedent_index_mm": {"label": "Soil wetness index (decaying 30-day rain)", "unit": "mm", "group": "Recent rainfall"},
    "rain_on_steep_mm": {"label": "Forecast rain on steep land", "unit": "mm", "group": "Forecast rainfall"},
    "drainage_density": {"label": "River and stream density", "unit": "km/km²", "group": "Terrain"},
    "built_up_fraction": {"label": "Built-up land", "unit": "% of area", "group": "Exposure"},
}

# Inputs named in SRS 4.3 that the prototype does not have yet (reported, never imputed).
UNAVAILABLE_FEATURES = {
    "soil": "Soil type and depth dataset not yet integrated",
    "urban_drainage": "Condition of culverts and urban drains is not mapped",
}


def format_feature(name: str, value: float | None) -> str:
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return "missing"
    info = FEATURE_INFO[name]
    if name == "log_population_density":
        return f"{np.exp(value):,.0f} people/km²"
    if name == "drainage_density":
        return f"{value:.1f} km/km²"
    if name in ("steep_area_fraction", "built_up_fraction"):
        return f"{value * 100:.0f}% of area"
    if name == "forecast_72h_percentile":
        return f"{value:.0f}th percentile"
    if name == "slope_deg":
        return f"{value:.0f}°"
    if name == "observed_7d_anomaly_ratio":
        return f"{value:.1f}× normal"
    return f"{value:,.0f} {info['unit']}"


@dataclass
class RainfallCube:
    dates: pd.DatetimeIndex
    area_ids: np.ndarray
    observed: np.ndarray  # [n_days, n_areas]
    forecast72: np.ndarray  # [n_days, n_areas], issued on each date
    observed_kind: str = "unknown"
    forecast_kind: str = "unknown"
    _clim: dict = field(default_factory=dict)

    def index_of(self, d: date) -> int | None:
        loc = self.dates.get_indexer([pd.Timestamp(d)])[0]
        return None if loc < 0 else int(loc)


def _copy_frame(db: Session, sql: str, params: dict) -> pd.DataFrame:
    """Read a large numeric result through COPY. Going through Python objects instead takes about ten times
    the memory for a full rainfall history (2 million rows)."""
    buf = io.BytesIO()
    with db.connection().connection.cursor() as cur, cur.copy(f"COPY ({sql}) TO STDOUT WITH (FORMAT csv)", params) as cp:
        for block in cp:
            buf.write(block)
    buf.seek(0)
    return pd.read_csv(buf, names=["area_id", "day", "mm"], dtype={"area_id": "int32", "day": "int32", "mm": "float32"})


def _grid(df: pd.DataFrame, first: int, n_days: int, ids: np.ndarray) -> np.ndarray:
    out = np.full((n_days, len(ids)), np.nan)
    known = np.isin(df.area_id.to_numpy(), ids)
    out[df.day.to_numpy()[known] - first, np.searchsorted(ids, df.area_id.to_numpy()[known])] = df.mm.to_numpy()[known].round(3)
    return out


def load_cube(db: Session, area_ids: list[int] | None = None, start: date | None = None) -> RainfallCube:
    params: dict = {"ids": None if area_ids is None else list(area_ids), "start": start}
    where = "(%(ids)s::int[] IS NULL OR area_id = ANY(%(ids)s::int[])) AND (%(start)s::date IS NULL OR {} >= %(start)s::date)"
    utc_day = "(issue_time AT TIME ZONE 'UTC')::date"
    obs = _copy_frame(db, f"SELECT area_id, date - DATE '1970-01-01', rainfall_mm FROM area_rainfall_daily WHERE {where.format('date')}",
                      params)
    # one forecast per area and issue day: the latest issued that day
    fc = _copy_frame(db, f"SELECT DISTINCT ON (area_id, {utc_day}) area_id, {utc_day} - DATE '1970-01-01', rainfall_estimate "
                         f"FROM weather_forecasts WHERE forecast_horizon = 72 AND area_id IS NOT NULL AND {where.format(utc_day)} "
                         f"ORDER BY area_id, {utc_day}, issue_time DESC", params)
    ids = np.array(sorted(set(obs.area_id) | set(fc.area_id) if area_ids is None else set(area_ids)))
    days = [f.day for f in (obs, fc) if len(f)]
    first, last = (int(min(d.min() for d in days)), int(max(d.max() for d in days))) if days else (0, -1)
    n_days = last - first + 1

    def kinds(table: str, day: str) -> str:
        sql = f"SELECT DISTINCT data_kind FROM {table} WHERE (CAST(:s AS date) IS NULL OR {day} >= :s) ORDER BY 1"
        return ",".join(db.scalars(text(sql), {"s": start})) or "none"

    return RainfallCube(
        dates=pd.date_range(pd.Timestamp("1970-01-01") + pd.Timedelta(days=first), periods=n_days, freq="D"), area_ids=ids,
        observed=_grid(obs, first, n_days, ids), forecast72=_grid(fc, first, n_days, ids),
        observed_kind=kinds("area_rainfall_daily", "date"), forecast_kind=kinds("weather_forecasts", utc_day),
    )


def rolling_sum(arr: np.ndarray, window: int) -> tuple[np.ndarray, np.ndarray]:
    """Trailing sum over ``window`` days ending at each row (inclusive) and the count of
    non-missing days in that window."""
    vals = np.nan_to_num(arr, nan=0.0)
    ok = (~np.isnan(arr)).astype(float)
    cs = np.vstack([np.zeros((1, arr.shape[1])), np.cumsum(vals, axis=0)])
    cn = np.vstack([np.zeros((1, arr.shape[1])), np.cumsum(ok, axis=0)])
    n = arr.shape[0]
    lo = np.clip(np.arange(n) + 1 - window, 0, None)
    s = np.round(cs[np.arange(n) + 1] - cs[lo], 6)  # running totals leave tiny errors that would break ties
    c = cn[np.arange(n) + 1] - cn[lo]
    c[: window - 1] = np.minimum(c[: window - 1], 0)  # incomplete window at the series start
    return s, c


def climatology(cube: RainfallCube, base_end: date | None = None) -> dict:
    """Per-sector, per-month distributions of 72 h and 7-day observed accumulations."""
    key = str(base_end)
    if key in cube._clim:
        return cube._clim[key]
    mask = np.ones(len(cube.dates), bool) if base_end is None else (cube.dates <= pd.Timestamp(base_end))
    s3, c3 = rolling_sum(cube.observed, 3)
    s7, c7 = rolling_sum(cube.observed, 7)
    s3 = np.where(c3 == 3, s3, np.nan)
    s7 = np.where(c7 == 7, s7, np.nan)
    months = cube.dates.month.values
    sorted72 = {}
    mean7 = np.full((12, len(cube.area_ids)), np.nan)
    for m in range(1, 13):
        rows = mask & (months == m)
        block = s3[rows]
        sorted72[m] = [np.sort(block[:, j][~np.isnan(block[:, j])]) for j in range(block.shape[1])]
        mean7[m - 1] = np.nanmean(s7[rows], axis=0) if rows.any() else np.nan
    out = {"sorted72": sorted72, "mean7": mean7}
    cube._clim[key] = out
    return out


def percentile_of(sorted_vals: np.ndarray, x: float) -> float:
    if np.isnan(x) or len(sorted_vals) < 20:
        return np.nan
    return 100.0 * np.searchsorted(sorted_vals, x, side="right") / len(sorted_vals)


def antecedent_index(observed: np.ndarray, di: int, days: int = 30) -> np.ndarray:
    """Decaying sum of the last ``days`` of rain; missing days are filled by scaling up the observed weight."""
    block = observed[max(0, di - days + 1): di + 1][::-1]
    w = API_DECAY ** np.arange(len(block))[:, None]
    ok = ~np.isnan(block)
    got = (w * ok).sum(axis=0)
    total = np.where(ok, block, 0.0)
    return np.where(got > 0, (w * total).sum(axis=0) * w.sum() / np.maximum(got, 1e-9), np.nan)


def static_info(exposure: pd.DataFrame, key: str, sub: str | None = None) -> np.ndarray:
    """One number per area from exposure_features.infrastructure_information; NaN when the layer is not loaded."""
    if "infrastructure_information" not in exposure:
        return np.full(len(exposure), np.nan)

    def get(info):
        v = info.get(key) if isinstance(info, dict) else None
        v = v.get(sub) if sub and isinstance(v, dict) else v
        return np.nan if v is None else float(v)

    return np.array([get(i) for i in exposure.infrastructure_information], dtype=float)


def _compact(cols: dict, compact: bool) -> pd.DataFrame:
    df = pd.DataFrame(cols)
    return df.astype({c: "float32" for c, t in df.dtypes.items() if t == "float64"}) if compact else df


def feature_matrix(
    cube: RainfallCube,
    exposure: pd.DataFrame,
    day_indices: np.ndarray,
    clim_base_end: date | None = None,
    compact: bool = False,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Features for every (issue day in ``day_indices``, area). ``exposure`` is indexed by
    area_id. Returns (features, quality) frames, both with columns issue_idx and area_id.
    ``compact`` stores the inputs in single precision, for training on years of data."""
    clim = climatology(cube, clim_base_end)
    s7, c7 = rolling_sum(cube.observed, 7)
    s30, c30 = rolling_sum(cube.observed, 30)
    s3, c3 = rolling_sum(cube.observed, 3)
    months = cube.dates.month.values
    ex = exposure.reindex(cube.area_ids)
    drainage, built = static_info(ex, "drainage_density"), static_info(ex, "land_cover", "built_up")
    steep = ex.steep_area_fraction.values.astype(float)

    n_a = len(cube.area_ids)
    rows = []
    for di in day_indices:
        m = months[di]
        fc = cube.forecast72[di]
        pct = np.array([percentile_of(clim["sorted72"][m][j], fc[j]) for j in range(n_a)])
        obs7 = np.where(c7[di] > 0, s7[di] * 7 / np.maximum(c7[di], 1), np.nan)
        obs30 = np.where(c30[di] > 0, s30[di] * 30 / np.maximum(c30[di], 1), np.nan)
        norm7 = clim["mean7"][m - 1]
        rows.append(_compact({
            "issue_idx": di,
            "area_id": cube.area_ids,
            "forecast_72h_mm": fc,
            "forecast_72h_percentile": pct,
            "observed_7d_mm": obs7,
            "observed_30d_mm": obs30,
            "observed_7d_anomaly_ratio": obs7 / np.maximum(norm7, 1.0),
            "elevation_m": ex.elevation.values,
            "slope_deg": ex.slope.values,
            "steep_area_fraction": ex.steep_area_fraction.values,
            "log_population_density": np.log(np.clip(ex.population_density.values.astype(float), 1, None)),
            "observed_3d_mm": np.where(c3[di] > 0, s3[di] * 3 / np.maximum(c3[di], 1), np.nan),
            "antecedent_index_mm": antecedent_index(cube.observed, di),
            "rain_on_steep_mm": fc * steep,
            "drainage_density": drainage,
            "built_up_fraction": built,
            "obs_days_7": c7[di],
            "obs_days_30": c30[di],
        }, compact))
    df = pd.concat(rows, ignore_index=True)
    quality = df[["issue_idx", "area_id", "obs_days_7", "obs_days_30"]].copy()
    quality["has_forecast"] = df.forecast_72h_mm.notna()
    quality["has_terrain"] = df.slope_deg.notna() & df.elevation_m.notna()
    quality["has_population"] = df.log_population_density.notna()
    return df.drop(columns=["obs_days_7", "obs_days_30"]), quality


def impact_labels(db: Session, cube: RainfallCube) -> np.ndarray:
    """Boolean [n_days, n_areas]: impact reported in area during the window after each issue day.
    The last WINDOW_DAYS rows have an incomplete window and are NaN."""
    imp = pd.read_sql(
        text("SELECT area_id, (event_time AT TIME ZONE 'UTC')::date AS d FROM impact_reports WHERE area_id IS NOT NULL"),
        db.connection(),
    )
    n_d, n_a = len(cube.dates), len(cube.area_ids)
    daily = np.zeros((n_d, n_a), bool)
    col = {a: j for j, a in enumerate(cube.area_ids)}
    for a, d in zip(imp.area_id, imp.d):
        di = cube.index_of(d)
        if di is not None and a in col:
            daily[di, col[a]] = True
    y = np.full((n_d, n_a), np.nan)
    for k in range(n_d - WINDOW_DAYS):
        y[k] = daily[k + 1 : k + 1 + WINDOW_DAYS].any(axis=0)
    return y
