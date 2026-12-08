"""Feature engineering shared by model training and live assessments.

Prediction task (SRS 4.2 Module C, defined explicitly as required):
    For a sector s and an issue date D (end of day), estimate the probability that
    at least one significant rainfall-related impact is reported in s during the
    72-hour window D+1 .. D+3, using only information available on D.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd
from sqlalchemy import text
from sqlalchemy.orm import Session

WINDOW_DAYS = 3

# Model inputs. Each has a physically expected direction (MONOTONE): more rain, steeper
# terrain or more people never lowers the estimated risk. Elevation is left free.
FEATURES = [
    "forecast_72h_mm",
    "forecast_72h_percentile",
    "observed_7d_mm",
    "observed_30d_mm",
    "elevation_m",
    "slope_deg",
    "steep_area_fraction",
    "log_population_density",
]
MONOTONE = {"forecast_72h_mm": 1, "forecast_72h_percentile": 1, "observed_7d_mm": 1, "observed_30d_mm": 1,
            "elevation_m": 0, "slope_deg": 1, "steep_area_fraction": 1, "log_population_density": 1}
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
}

# Inputs named in SRS 4.3 that the prototype does not have yet (reported, never imputed).
UNAVAILABLE_FEATURES = {
    "land_cover": "Land-cover dataset not yet integrated",
    "drainage": "Drainage / hydrological dataset not available",
}


def format_feature(name: str, value: float | None) -> str:
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return "missing"
    info = FEATURE_INFO[name]
    if name == "log_population_density":
        return f"{np.exp(value):,.0f} people/km²"
    if name == "steep_area_fraction":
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


def load_cube(db: Session, area_ids: list[int] | None = None, start: date | None = None) -> RainfallCube:
    params: dict = {}
    where = ""
    if area_ids is not None:
        where = " AND area_id = ANY(:ids)"
        params["ids"] = list(area_ids)
    if start is not None:
        where += " AND date >= :start"
        params["start"] = start
    obs = pd.read_sql(
        text(f"SELECT area_id, date, rainfall_mm, data_kind FROM area_rainfall_daily WHERE true{where}"),
        db.connection(), params=params,
    )
    fwhere = where.replace("date", "issue_time").replace(":start", "CAST(:start AS timestamptz)")
    fc = pd.read_sql(
        text(
            "SELECT area_id, issue_time, rainfall_estimate, data_kind FROM weather_forecasts "
            f"WHERE forecast_horizon = 72 AND area_id IS NOT NULL{fwhere}"
        ),
        db.connection(), params=params,
    )
    # one forecast per area and issue day: the latest issued that day
    fc["date"] = pd.to_datetime(fc.issue_time, utc=True).dt.tz_localize(None).dt.normalize()
    fc = fc.sort_values("issue_time").drop_duplicates(["area_id", "date"], keep="last")
    if area_ids is None:
        area_ids = sorted(set(obs.area_id) | set(fc.area_id))
    ids = np.array(sorted(area_ids))
    all_dates = pd.concat([pd.to_datetime(obs.date), fc.date]) if len(fc) else pd.to_datetime(obs.date)
    if all_dates.empty:
        dates = pd.DatetimeIndex([])
    else:
        dates = pd.date_range(pd.Timestamp(all_dates.min()), pd.Timestamp(all_dates.max()), freq="D")
    o = obs.pivot_table(index="date", columns="area_id", values="rainfall_mm", aggfunc="mean")
    o.index = pd.to_datetime(o.index)
    o = o.reindex(index=dates, columns=ids)
    f = fc.pivot_table(index="date", columns="area_id", values="rainfall_estimate", aggfunc="mean")
    f.index = pd.to_datetime(f.index)
    f = f.reindex(index=dates, columns=ids)
    kinds_o = sorted(obs.data_kind.unique())
    kinds_f = sorted(fc.data_kind.unique())
    return RainfallCube(
        dates=dates, area_ids=ids, observed=o.values.astype(float), forecast72=f.values.astype(float),
        observed_kind=",".join(kinds_o) or "none", forecast_kind=",".join(kinds_f) or "none",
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
    s = cs[np.arange(n) + 1] - cs[lo]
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


def feature_matrix(
    cube: RainfallCube,
    exposure: pd.DataFrame,
    day_indices: np.ndarray,
    clim_base_end: date | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Features for every (issue day in ``day_indices``, area). ``exposure`` is indexed by
    area_id. Returns (features, quality) frames, both with columns issue_idx and area_id."""
    clim = climatology(cube, clim_base_end)
    s7, c7 = rolling_sum(cube.observed, 7)
    s30, c30 = rolling_sum(cube.observed, 30)
    months = cube.dates.month.values
    ex = exposure.reindex(cube.area_ids)

    n_a = len(cube.area_ids)
    rows = []
    for di in day_indices:
        m = months[di]
        fc = cube.forecast72[di]
        pct = np.array([percentile_of(clim["sorted72"][m][j], fc[j]) for j in range(n_a)])
        obs7 = np.where(c7[di] > 0, s7[di] * 7 / np.maximum(c7[di], 1), np.nan)
        obs30 = np.where(c30[di] > 0, s30[di] * 30 / np.maximum(c30[di], 1), np.nan)
        norm7 = clim["mean7"][m - 1]
        rows.append(pd.DataFrame({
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
            "obs_days_7": c7[di],
            "obs_days_30": c30[di],
        }))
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
