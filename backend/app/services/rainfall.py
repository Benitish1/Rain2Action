"""Module A: rainfall accumulation, historical comparison and anomaly analysis (FR-015 to FR-018)."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..models import RainfallThreshold


def area_series(db: Session, sector_ids: list[int], start: date | None = None, end: date | None = None) -> pd.DataFrame:
    """Daily areal rainfall for a set of sectors (area-weighted mean). Columns: date, rainfall_mm,
    coverage (share of area with data), data_kind."""
    df = pd.read_sql(text(
        "SELECT r.date, SUM(r.rainfall_mm * e.area_km2) / NULLIF(SUM(CASE WHEN r.rainfall_mm IS NOT NULL THEN e.area_km2 END), 0) AS rainfall_mm, "
        "SUM(CASE WHEN r.rainfall_mm IS NOT NULL THEN e.area_km2 ELSE 0 END) / NULLIF(SUM(e.area_km2), 0) AS coverage, "
        "string_agg(DISTINCT r.data_kind, ',') AS data_kind "
        "FROM area_rainfall_daily r JOIN exposure_features e ON e.area_id = r.area_id "
        "WHERE r.area_id = ANY(:ids) AND (CAST(:s AS date) IS NULL OR r.date >= :s) AND (CAST(:e AS date) IS NULL OR r.date <= :e) "
        "GROUP BY r.date ORDER BY r.date"
    ), db.connection(), params={"ids": sector_ids, "s": start, "e": end})
    df["date"] = pd.to_datetime(df["date"])
    return df


def forecast_series(db: Session, sector_ids: list[int], start: date, end: date) -> pd.DataFrame:
    df = pd.read_sql(text(
        "SELECT (f.issue_time AT TIME ZONE 'UTC')::date AS issue_date, "
        "SUM(f.rainfall_estimate * e.area_km2) / NULLIF(SUM(e.area_km2), 0) AS forecast_72h_mm, "
        "string_agg(DISTINCT f.data_kind, ',') AS data_kind, string_agg(DISTINCT f.forecast_source, ' | ') AS source "
        "FROM weather_forecasts f JOIN exposure_features e ON e.area_id = f.area_id "
        "WHERE f.area_id = ANY(:ids) AND f.forecast_horizon = 72 "
        "AND f.issue_time >= CAST(:s AS timestamptz) AND f.issue_time < CAST(:e AS timestamptz) + interval '1 day' "
        "GROUP BY 1 ORDER BY 1"
    ), db.connection(), params={"ids": sector_ids, "s": f"{start} 00:00:00+00", "e": f"{end} 00:00:00+00"})
    return df


def accumulation(series: pd.DataFrame, end: date, days: int) -> dict:
    start = end - timedelta(days=days - 1)
    w = series[(series.date >= pd.Timestamp(start)) & (series.date <= pd.Timestamp(end))]
    n_obs = int(w.rainfall_mm.notna().sum())
    total = float(w.rainfall_mm.sum()) if n_obs else None
    return {
        "start": start, "end": end, "days": days, "total_mm": None if total is None else round(total, 1),
        "days_with_data": n_obs, "complete": n_obs == days,
        "max_daily_mm": None if not n_obs else round(float(w.rainfall_mm.max()), 1),
        "data_kind": ",".join(sorted(set(",".join(w.data_kind.dropna()).split(",")) - {""})),
    }


def historical_comparison(series: pd.DataFrame, end: date, days: int, value: float | None = None,
                          min_years: int = 5) -> dict:
    """Compare a ``days``-day total ending on ``end`` (or ``value``) with the same calendar window in
    previous years (FR-016, FR-017)."""
    s = series.set_index("date").rainfall_mm
    current = value if value is not None else accumulation(series, end, days)["total_mm"]
    totals = {}
    first_year = s.index.min().year if len(s) else end.year
    for y in range(first_year, end.year):
        try:
            e = end.replace(year=y)
        except ValueError:  # 29 Feb
            e = end.replace(year=y, day=28)
        w = s[(s.index > pd.Timestamp(e - timedelta(days=days))) & (s.index <= pd.Timestamp(e))]
        if w.notna().sum() >= days * 0.9:
            totals[y] = float(w.sum() * days / w.notna().sum())
    vals = np.array(list(totals.values()))
    if current is None or len(vals) < min_years:
        return {"current_mm": current, "years_compared": len(vals), "status": "insufficient_history"}
    mean, sd = vals.mean(), vals.std(ddof=1)
    pct = 100.0 * (vals < current).mean()
    rank = int((vals > current).sum()) + 1
    if pct >= 95:
        label = "exceptionally wet"
    elif pct >= 80:
        label = "much wetter than usual"
    elif pct >= 60:
        label = "wetter than usual"
    elif pct > 40:
        label = "near normal"
    elif pct > 20:
        label = "drier than usual"
    else:
        label = "much drier than usual"
    return {
        "current_mm": round(current, 1), "years_compared": len(vals),
        "period": [min(totals), max(totals)], "mean_mm": round(mean, 1), "median_mm": round(float(np.median(vals)), 1),
        "p90_mm": round(float(np.percentile(vals, 90)), 1), "max_mm": round(float(vals.max()), 1),
        "ratio_to_mean": round(current / mean, 2) if mean > 0 else None,
        "z_score": round((current - mean) / sd, 2) if sd > 0 else None,
        "percentile": round(pct, 1), "rank": rank, "label": label, "status": "ok",
        "yearly_totals": [{"year": y, "total_mm": round(v, 1)} for y, v in totals.items()],
    }


def threshold_checks(db: Session, totals: dict[int, float | None]) -> list[dict]:
    """``totals`` maps accumulation hours -> mm. Placeholder thresholds are reported as such (FR-018)."""
    out = []
    for t in db.scalars(select(RainfallThreshold).where(RainfallThreshold.approval_status != "retired")
                        .order_by(RainfallThreshold.accumulation_hours, RainfallThreshold.threshold_mm)):
        v = totals.get(t.accumulation_hours)
        out.append({
            "threshold_id": t.threshold_id, "name": t.name, "hours": t.accumulation_hours, "threshold_mm": t.threshold_mm,
            "level": t.level, "approval_status": t.approval_status, "value_mm": v,
            "exceeded": None if v is None else bool(v >= t.threshold_mm),
            "note": None if t.approval_status == "approved" else "Placeholder threshold: not official warning criteria.",
        })
    return out
