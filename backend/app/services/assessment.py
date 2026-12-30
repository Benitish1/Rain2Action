"""Assessment engine: turns features + model output into stored, explained assessments."""

from __future__ import annotations

import copy
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone

import numpy as np
import pandas as pd
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import AssessmentRun, GeographicArea, Notification, RiskAssessment, User
from . import recommendations as rec_engine
from .features import (
    FEATURE_INFO,
    CONTEXT_FEATURES,
    EXTENDED_FEATURES,
    UNAVAILABLE_FEATURES,
    WINDOW_DAYS,
    RainfallCube,
    feature_matrix,
    format_feature,
    load_cube,
)
from .delivery import notify as notify_user
from .risk_model import LoadedModel, categorize, load_active_model, risk_config

CATEGORY_ORDER = ["Insufficient Data", "Low", "Moderate", "High", "Very High"]
NOTIFY_ROLES = {"admin", "meteorologist", "disaster_officer"}


def window_label(start: date, end: date) -> str:
    if start.month == end.month:
        return f"{start.day}–{end.day} {end.strftime('%b %Y')}"
    return f"{start.strftime('%d %b')} – {end.strftime('%d %b %Y')}"


def _sector_frame(db: Session) -> pd.DataFrame:
    return pd.read_sql(
        text(
            "SELECT s.area_id, s.area_name, s.code, d.area_id AS district_id, d.area_name AS district, "
            "p.area_name AS province FROM geographic_areas s "
            "JOIN geographic_areas d ON d.area_id = s.parent_area_id "
            "JOIN geographic_areas p ON p.area_id = d.parent_area_id "
            "WHERE s.administrative_level = 'sector' ORDER BY s.area_id"
        ),
        db.connection(),
    ).set_index("area_id")


def _explain(row_contrib: np.ndarray, row: pd.Series, features: list[str]) -> list[dict]:
    items = []
    for name, c in zip(features, row_contrib):
        v = row.get(name)
        items.append({
            "feature": name,
            "label": FEATURE_INFO[name]["label"],
            "group": FEATURE_INFO[name]["group"],
            "value": None if pd.isna(v) else float(v),
            "value_text": format_feature(name, None if pd.isna(v) else float(v)),
            "contribution": round(float(c), 4),
            "direction": "increases" if c > 0 else "decreases",
        })
    items.sort(key=lambda x: abs(x["contribution"]), reverse=True)
    return items


def _confidence(p: float, p_low: float, p_high: float, q: pd.Series, quality: str, province_metrics: dict | None,
                cfg: dict, demo: bool, range_method: str) -> tuple[str, dict]:
    penalties: list[str] = []
    if quality == "partial":
        penalties.append("Some exposure inputs are missing for this area.")
    if q.obs_days_7 < 7:
        penalties.append(f"{int(7 - q.obs_days_7)} day(s) of rainfall observations missing in the past week.")
    cuts = [c["min_probability"] for c in cfg["risk_categories"][1:]]
    if any(c / 1.35 <= p <= c * 1.35 for c in cuts):
        penalties.append("The estimate is close to a category boundary.")
    if categorize(p_low, cfg) != categorize(p_high, cfg):
        penalties.append(
            f"Plausible forecast error could change the category ({categorize(p_low, cfg)} to {categorize(p_high, cfg)})."
        )
    if province_metrics and province_metrics.get("recall_high") is not None and province_metrics["recall_high"] < 0.4:
        penalties.append("In testing, the model detected fewer than 40% of past impacts in this province at the High level.")
    level = "High" if not penalties else ("Medium" if len(penalties) == 1 else "Low")
    notes = list(penalties)
    if demo and level == "High":
        level = "Medium"
        notes.append("Confidence is capped at Medium because the model was trained on simulated impact records.")
    return level, {
        "level": level,
        "probability": round(p, 4),
        "probability_range": [round(p_low, 4), round(p_high, 4)],
        "range_method": range_method,
        "reasons": notes,
        "limitations": [
            "This is a decision-support estimate, not an official warning.",
            "Estimated exposure is not confirmed damage.",
            *[f"{k.replace('_', ' ').title()}: {v}" for k, v in UNAVAILABLE_FEATURES.items()],
        ],
    }


def _scaled_cube(cube: RainfallCube, di: int, scale: float) -> RainfallCube:
    c = copy.copy(cube)
    c.forecast72 = cube.forecast72.copy()
    c.forecast72[di] = cube.forecast72[di] * scale
    return c


def run_assessments(
    db: Session,
    issue_dates: list[date],
    mode: str = "operational",
    user_id: int | None = None,
    with_recommendations: bool | None = None,
    notify: bool | None = None,
    cube: RainfallCube | None = None,
) -> list[AssessmentRun]:
    settings = get_settings()
    cfg = risk_config()
    model = load_active_model(db)
    if model is None:
        raise RuntimeError("No active model. Train a model first (scripts/seed.py or POST /api/models/train).")
    with_recommendations = (mode == "operational") if with_recommendations is None else with_recommendations
    notify = (mode == "operational") if notify is None else notify

    sectors = _sector_frame(db)
    exposure = pd.read_sql(text("SELECT * FROM exposure_features"), db.connection()).set_index("area_id")
    cube = cube or load_cube(db, list(sectors.index))
    base_end = date.fromisoformat(model.record.training_dataset.get("climatology_base_period_end", "2021-12-31"))
    by_prov = (model.record.evaluation_metrics or {}).get("by_province_test", {}) or {}
    dq = cfg["data_quality"]
    simulated = "simulated" in cube.observed_kind or "simulated" in cube.forecast_kind or model.record.trained_on_simulated_data
    data_kind = "simulated" if simulated else "derived"

    runs = []
    for issue in issue_dates:
        valid_from, valid_to = issue + timedelta(days=1), issue + timedelta(days=WINDOW_DAYS)
        run = AssessmentRun(issue_date=issue, valid_from=valid_from, valid_to=valid_to, mode=mode,
                            model_id=model.record.model_id, status="running", triggered_by=user_id, data_kind=data_kind)
        db.add(run)
        db.flush()
        try:
            _run_one(db, run, cube, sectors, exposure, model, cfg, dq, base_end, by_prov, settings.demo_mode and simulated,
                     with_recommendations, notify)
            run.status = "completed"
        except Exception as exc:  # recorded for NFR-005, then re-raised
            run.status = "failed"
            run.error_message = str(exc)[:2000]
            run.finished_at = datetime.now(timezone.utc)
            db.commit()
            raise
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
        runs.append(run)
    return runs


def probability_range(model: LoadedModel, scaled: list[pd.DataFrame], p: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """10th to 90th percentile over model uncertainty and forecast error. Always contains the estimate itself."""
    if model.members and model.error_factors:
        runs = np.concatenate([model.predict_members(X) for X in scaled])
        lo, hi = np.percentile(runs, [10, 90], axis=0)
    else:  # models trained before uncertainty estimation existed
        runs = np.stack([model.predict(X) for X in scaled])
        lo, hi = runs.min(axis=0), runs.max(axis=0)
    return np.minimum(lo, p), np.maximum(hi, p)


def range_method(model: LoadedModel) -> str:
    if model.members and model.error_factors:
        return (f"10th to 90th percentile of {len(model.members) * len(model.error_factors)} runs: {len(model.members)} models "
                f"trained on resampled months, each with the forecast scaled by {model.error_factors[0]:.2f}× to "
                f"{model.error_factors[-1]:.2f}× (past forecast errors).")
    return "Model re-run with the 72 h forecast scaled to 0.7× and 1.4× (typical forecast error)."


def _run_one(db, run, cube, sectors, exposure, model: LoadedModel, cfg, dq, base_end, by_prov, demo,
             with_recommendations, notify):
    issue = run.issue_date
    di = cube.index_of(issue)
    assess_time = datetime.combine(issue, time(18, 0), tzinfo=timezone.utc)
    window = window_label(run.valid_from, run.valid_to)

    if di is None:
        X = pd.DataFrame({"area_id": cube.area_ids})
        for f in EXTENDED_FEATURES + CONTEXT_FEATURES:
            X[f] = np.nan
        Q = pd.DataFrame({"area_id": cube.area_ids, "obs_days_7": 0, "obs_days_30": 0, "has_forecast": False,
                          "has_terrain": False, "has_population": False})
    else:
        X, Q = feature_matrix(cube, exposure, np.array([di]), clim_base_end=base_end)

    reasons_insufficient: dict[int, list[str]] = {}
    for _, q in Q.iterrows():
        r = []
        if dq.get("require_forecast", True) and not q.has_forecast:
            r.append("No 72 h rainfall forecast available for this issue date.")
        if q.obs_days_7 < dq["min_obs_days_last_7"]:
            r.append(f"Only {int(q.obs_days_7)} of the last 7 days have rainfall observations.")
        if q.obs_days_30 < dq["min_obs_fraction_last_30"] * 30:
            r.append(f"Only {int(q.obs_days_30)} of the last 30 days have rainfall observations.")
        if dq.get("require_terrain", True) and not q.has_terrain:
            r.append("Terrain information missing.")
        if r:
            reasons_insufficient[int(q.area_id)] = r

    ok = ~X.area_id.isin(reasons_insufficient.keys())
    p = np.full(len(X), np.nan)
    contrib = np.zeros((len(X), len(model.features)))
    p_lo = np.full(len(X), np.nan)
    p_hi = np.full(len(X), np.nan)
    if ok.any():
        p[ok.values] = model.predict(X[ok])
        contrib[ok.values] = model.contributions(X[ok])
        scaled = [feature_matrix(_scaled_cube(cube, di, k), exposure, np.array([di]), clim_base_end=base_end)[0][ok.values]
                  for k in model.error_factors or [0.7, 1.4]]
        p_lo[ok.values], p_hi[ok.values] = probability_range(model, scaled, p[ok.values])

    rows: list[RiskAssessment] = []
    counts: Counter = Counter()
    Qi = Q.set_index("area_id")
    for i, row in X.reset_index(drop=True).iterrows():
        aid = int(row.area_id)
        meta = sectors.loc[aid]
        ex = exposure.loc[aid] if aid in exposure.index else None
        q = Qi.loc[aid]
        # full precision: tree models split on exact values, and the simulator scores these again
        fvals = {f: (None if pd.isna(row.get(f)) else float(row.get(f))) for f in EXTENDED_FEATURES + CONTEXT_FEATURES}
        if aid in reasons_insufficient:
            cat, score, level = "Insufficient Data", None, None
            quality = "insufficient"
            factors = [{"feature": "data_quality", "label": "Data availability", "group": "Data quality",
                        "value_text": "insufficient", "contribution": 0, "direction": "unknown",
                        "reasons": reasons_insufficient[aid]}]
            conf = {"level": None, "reasons": reasons_insufficient[aid],
                    "limitations": ["Missing data is not treated as low risk. Review this area manually."]}
        else:
            score = float(p[i])
            cat = categorize(score, cfg)
            quality = "complete" if q.has_population else "partial"
            factors = _explain(contrib[i], row, model.features)
            level, conf = _confidence(score, float(min(p_lo[i], p_hi[i])), float(max(p_lo[i], p_hi[i])), q, quality,
                                      by_prov.get(meta.province), cfg, demo, range_method(model))
        counts[cat] += 1
        impact = None
        if ex is not None:
            impact = {
                "exposure": {
                    "population_estimate": None if pd.isna(ex.population_estimate) else round(float(ex.population_estimate)),
                    "population_density": None if pd.isna(ex.population_density) else round(float(ex.population_density)),
                    "health_facilities": None if pd.isna(ex.health_facilities) else int(ex.health_facilities),
                    "schools": None if pd.isna(ex.schools) else int(ex.schools),
                    "main_roads_km": None if pd.isna(ex.main_roads_km) else round(float(ex.main_roads_km), 1),
                    "steep_area_fraction": None if pd.isna(ex.steep_area_fraction) else round(float(ex.steep_area_fraction), 3),
                    "area_km2": None if pd.isna(ex.area_km2) else round(float(ex.area_km2), 1),
                },
                "summary": _impact_text(meta.area_name, cat, ex, window),
                "disclaimer": "Estimated exposure only: these people and assets are located in the area; this is not confirmed damage.",
            }
        rows.append(RiskAssessment(
            run_id=run.run_id, area_id=aid, assessment_time=assess_time, valid_from=run.valid_from,
            valid_to=run.valid_to, risk_score=None if score is None else round(score, 5), risk_category=cat,
            confidence_level=level if cat != "Insufficient Data" else None, confidence_information=conf,
            contributing_factors=factors[:7], feature_values=fvals, impact_summary=impact,
            model_version=f"{model.record.model_name} v{model.record.version} ({model.record.algorithm})",
            data_quality_status=quality, data_kind=run.data_kind,
        ))
    db.add_all(rows)
    db.flush()

    if with_recommendations:
        for a in rows:
            if a.risk_category in ("Moderate", "High", "Very High"):
                meta = sectors.loc[a.area_id]
                for r in rec_engine.generate(a, meta.area_name, meta.district, window):
                    r.assessment_id = a.assessment_id
                    db.add(r)

    run.n_areas = len(rows)
    run.category_counts = {c: counts.get(c, 0) for c in CATEGORY_ORDER}

    if notify:
        _notify(db, run, rows, sectors, cfg, window)


def _impact_text(name: str, cat: str, ex, window: str) -> str:
    if cat in ("Low", "Insufficient Data"):
        return f"No significant rainfall impact is anticipated for {name} for {window} on current information." if cat == "Low" \
            else f"Impact cannot be assessed for {name} because input data are insufficient."
    parts = []
    if not pd.isna(ex.population_estimate):
        parts.append(f"about {ex.population_estimate:,.0f} residents")
    if not pd.isna(ex.health_facilities) and ex.health_facilities:
        parts.append(f"{int(ex.health_facilities)} mapped health facilit{'y' if ex.health_facilities == 1 else 'ies'}")
    if not pd.isna(ex.schools) and ex.schools:
        parts.append(f"{int(ex.schools)} mapped school{'s' if ex.schools != 1 else ''}")
    if not pd.isna(ex.main_roads_km) and ex.main_roads_km > 0.5:
        parts.append(f"{ex.main_roads_km:,.0f} km of main roads")
    hazards = []
    if not pd.isna(ex.steep_area_fraction) and ex.steep_area_fraction >= 0.35:
        hazards.append("landslides on steep slopes")
    if not pd.isna(ex.population_density) and ex.population_density >= 1500:
        hazards.append("surface and urban flooding")
    if not hazards:
        hazards.append("localised flooding")
    exposure = ", ".join(parts) if parts else "people and assets"
    return (f"{name} is assessed {cat} for {window}. Potential impacts include {' and '.join(hazards)}. "
            f"Exposed within the sector: {exposure}.")


def _notify(db: Session, run: AssessmentRun, rows: list[RiskAssessment], sectors: pd.DataFrame, cfg: dict, window: str):
    flagged = [a for a in rows if a.risk_category in cfg.get("notify_categories", ["High", "Very High"])]
    if not flagged:
        return
    flagged.sort(key=lambda a: a.risk_score or 0, reverse=True)
    users = db.scalars(select(User).where(User.account_status == "active")).all()
    names = [f"{sectors.loc[a.area_id].area_name} ({sectors.loc[a.area_id].district}, {a.risk_category})" for a in flagged[:6]]
    more = f" and {len(flagged) - 6} more" if len(flagged) > 6 else ""
    vh = sum(a.risk_category == "Very High" for a in flagged)
    for u in users:
        if u.role in NOTIFY_ROLES:
            notify_user(db, Notification(
                user_id=u.user_id, run_id=run.run_id, assessment_id=flagged[0].assessment_id,
                title=f"{len(flagged)} sectors assessed High or Very High for {window}",
                notification_message=f"New assessment issued {run.issue_date:%d %b %Y}: " + "; ".join(names) + more + ".",
                priority="urgent" if vh else "high",
            ))
        elif u.role == "district_authority" and u.area_id is not None:
            mine = [a for a in flagged if int(sectors.loc[a.area_id].district_id) == u.area_id]
            if mine:
                notify_user(db, Notification(
                    user_id=u.user_id, run_id=run.run_id, assessment_id=mine[0].assessment_id,
                    title=f"{len(mine)} sector(s) in your district assessed High or Very High for {window}",
                    notification_message="; ".join(
                        f"{sectors.loc[a.area_id].area_name} ({a.risk_category})" for a in mine) + ".",
                    priority="urgent" if any(a.risk_category == "Very High" for a in mine) else "high",
                ))
