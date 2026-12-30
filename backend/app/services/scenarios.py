"""Climate scenario simulator: "what if the next 72 hours were wetter?"

A scenario changes the rainfall inputs of an existing assessment run and scores the sectors again with the model
that produced the run. Nothing is stored as an assessment, no recommendation or notification is created.
"""

from __future__ import annotations

from collections import Counter
from datetime import date

import numpy as np
import pandas as pd
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..models import AssessmentRun, RiskAssessment
from .features import percentile_of
from .infrastructure import exposure_frame
from .risk_model import LoadedModel, categorize, load_model, risk_config

RANK = {"Insufficient Data": -1, "Low": 0, "Moderate": 1, "High": 2, "Very High": 3}
ANTECEDENT = ["observed_3d_mm", "observed_7d_mm", "observed_30d_mm", "antecedent_index_mm"]
PRESETS = [
    {"key": "wetter", "name": "Wetter than forecast (+30%)", "forecast_multiplier": 1.3},
    {"key": "extreme", "name": "Extreme event (+80 mm in 72 h)", "forecast_add_mm": 80},
    {"key": "wet_soil", "name": "Saturated ground (past rain ×2)", "antecedent_multiplier": 2.0},
    {"key": "compound", "name": "Heavy rain on wet ground", "forecast_multiplier": 1.5, "forecast_add_mm": 30, "antecedent_multiplier": 1.5},
    {"key": "drier", "name": "Drier than forecast (−50%)", "forecast_multiplier": 0.5},
]

_clim: dict[tuple, dict[int, np.ndarray]] = {}


def month_climatology(db: Session, month: int, base_end: date, area_ids: list[int] | None = None) -> dict[int, np.ndarray]:
    """Sorted 72 h totals per sector for one calendar month: the same definition as features.climatology, but
    read for a single month, so the simulator does not load the whole rainfall history into memory."""
    key = (month, base_end)
    if key in _clim:
        return _clim[key]
    rows = db.execute(text(
        "SELECT area_id, array_agg(s ORDER BY s) FROM (SELECT area_id, date, SUM(rainfall_mm) OVER w AS s, COUNT(rainfall_mm) OVER w AS n, "
        " MIN(date) OVER w AS d0 FROM area_rainfall_daily WHERE date <= :e "
        " AND (EXTRACT(month FROM date) = :m OR EXTRACT(month FROM date + 2) = :m) "
        " AND (CAST(:ids AS int[]) IS NULL OR area_id = ANY(:ids)) "
        " WINDOW w AS (PARTITION BY area_id ORDER BY date ROWS 2 PRECEDING)) x "
        "WHERE n = 3 AND d0 = date - 2 AND EXTRACT(month FROM date) = :m GROUP BY area_id"),
        {"e": base_end, "m": month, "ids": area_ids}).all()
    out = {a: np.sort(np.round(np.array(v, dtype=float), 6)) for a, v in rows}
    if area_ids is None:
        if len(_clim) >= 6:
            _clim.pop(next(iter(_clim)))
        _clim[key] = out
    return out


def apply(X: pd.DataFrame, steep: np.ndarray, clim: dict[int, np.ndarray], *, forecast_multiplier: float = 1.0,
          forecast_add_mm: float = 0.0, antecedent_multiplier: float = 1.0) -> pd.DataFrame:
    """Change the rainfall inputs and everything derived from them, so the inputs stay consistent."""
    out = X.copy()
    out["forecast_72h_mm"] = (X.forecast_72h_mm * forecast_multiplier + forecast_add_mm).clip(lower=0)
    out["forecast_72h_percentile"] = [percentile_of(clim.get(a, np.array([])), f) for a, f in zip(X.index, out.forecast_72h_mm)]
    for c in ANTECEDENT:
        if c in out:
            out[c] = X[c] * antecedent_multiplier
    if "rain_on_steep_mm" in out:
        out["rain_on_steep_mm"] = out.forecast_72h_mm * steep
    return out


def _inputs(rows: list, features: list[str]) -> pd.DataFrame:
    df = pd.DataFrame([r.feature_values or {} for r in rows], index=[r.area_id for r in rows])
    return df.reindex(columns=sorted(set(features) | set(ANTECEDENT) | {"steep_area_fraction", "forecast_72h_mm"})).astype(float)


def _base_end(model: LoadedModel) -> date:
    return date.fromisoformat(model.record.training_dataset.get("climatology_base_period_end", "2021-12-31"))


def beyond_training(model: LoadedModel, forecast: pd.Series) -> int:
    rng = (model.record.evaluation_metrics or {}).get("training_range", {}).get("forecast_72h_mm")
    return int((forecast > rng[1]).sum()) if rng else 0


def simulate(db: Session, run: AssessmentRun, params: dict, area_ids: set[int] | None = None) -> dict:
    model, cfg = load_model(db, run.model), risk_config()
    rows = db.execute(text("SELECT area_id, assessment_id, risk_score, risk_category, feature_values FROM risk_assessments "
                           "WHERE run_id = :r ORDER BY area_id"), {"r": run.run_id}).all()
    change = {k: params[k] for k in ("forecast_multiplier", "forecast_add_mm", "antecedent_multiplier")}
    changed = change != {"forecast_multiplier": 1.0, "forecast_add_mm": 0.0, "antecedent_multiplier": 1.0}
    use = [r for r in rows if r.risk_score is not None and changed and (area_ids is None or r.area_id in area_ids)]
    new: dict[int, tuple[float, float]] = {}
    beyond = 0
    if use:
        X = _inputs(use, model.features)
        Z = apply(X, X.steep_area_fraction.to_numpy(), month_climatology(db, run.issue_date.month, _base_end(model)), **change)
        beyond = beyond_training(model, Z.forecast_72h_mm)
        new = {a: (float(p), float(f)) for a, p, f in zip(Z.index, model.predict(Z), Z.forecast_72h_mm)}

    ex = exposure_frame(db).set_index("area_id")
    out = []
    for r in rows:
        m = ex.loc[r.area_id]
        fc = (r.feature_values or {}).get("forecast_72h_mm")
        p, f = new.get(r.area_id, (r.risk_score, fc))
        cat = r.risk_category if r.area_id not in new else categorize(p, cfg)
        out.append({"area_id": r.area_id, "assessment_id": r.assessment_id, "area_name": m.area_name, "district": m.district,
                    "district_id": int(m.district_id), "province": m.province, "province_id": int(m.province_id),
                    "in_scope": r.area_id in new, "baseline_score": r.risk_score, "baseline_category": r.risk_category,
                    "risk_score": p, "risk_category": cat, "delta": None if p is None else p - r.risk_score,
                    "category_change": RANK[cat] - RANK[r.risk_category], "forecast_72h_mm": f, "baseline_forecast_72h_mm": fc})

    def summary(key: str) -> dict:
        hit = [r["area_id"] for r in out if RANK[r[key]] >= 2]
        e = ex.loc[hit]
        return {"category_counts": dict(Counter(r[key] for r in out)), "sectors_high": len(hit),
                "population": round(float(e.population_estimate.sum())), "health_facilities": int(e.health_facilities.sum()),
                "schools": int(e.schools.sum()), "road_km": round(float(e.main_roads_km.fillna(0).sum()), 1),
                "at_risk_road_km": round(float(e.at_risk_road_km.fillna(0).sum()), 1)}

    return {"parameters": params, "areas": out,
            "summary": {"baseline": summary("baseline_category"), "scenario": summary("risk_category"),
                        "sectors_up": sum(r["category_change"] > 0 for r in out), "sectors_down": sum(r["category_change"] < 0 for r in out),
                        "beyond_training_range": beyond,
                        "not_assessed": sum(r["risk_category"] == "Insufficient Data" for r in out)}}


def sensitivity(db: Session, a: RiskAssessment) -> dict:
    """How one sector's likelihood responds to forecast rainfall, and the forecast at which its category changes."""
    if a.risk_score is None or not a.run.model:
        return {"status": "not_assessed", "points": []}
    model, cfg = load_model(db, a.run.model), risk_config()
    X = _inputs([a], model.features)
    clim = month_climatology(db, a.run.issue_date.month, _base_end(model), [a.area_id])
    now = float(X.forecast_72h_mm.iloc[0])
    grid = np.unique(np.append(np.linspace(0, max(150.0, now * 1.5), 61), now))
    Z = pd.concat([X] * len(grid))
    Z["forecast_72h_mm"] = grid
    Z = apply(Z, X.steep_area_fraction.iloc[0], clim)
    p = model.predict(Z)
    changes = []
    for c in cfg["risk_categories"][1:]:
        over = np.nonzero(p >= c["min_probability"])[0]
        changes.append({"category": c["name"], "forecast_mm": round(float(grid[over[0]])) if len(over) else None})
    return {"status": "ok", "current_mm": now, "points": [{"forecast_mm": round(float(g), 1), "risk_score": round(float(v), 4)}
                                                          for g, v in zip(grid, p)],
            "category_starts": changes, "beyond_training_range": beyond_training(model, Z.forecast_72h_mm) > 0,
            "note": "Only forecast rainfall changes; past rainfall, terrain and population stay as assessed."}


