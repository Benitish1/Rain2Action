from datetime import date, timedelta

import pandas as pd
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import AssessmentRun, GeographicArea, RiskAssessment, User
from ..security import audit, can, get_current_user, require
from ..services import rainfall as rf
from ..services.assessment import run_assessments
from ..services.delivery import deliver_pending
from ..services.scenarios import sensitivity
from ..services.features import FEATURE_INFO, UNAVAILABLE_FEATURES
from .common import CATEGORY_RANK, check_area_scope, get_run, run_out, sector_ids_for

router = APIRouter(tags=["assessments"])

_BASE_SQL = (
    "SELECT a.assessment_id, a.area_id, s.area_name, s.code, d.area_id AS district_id, d.area_name AS district, "
    "p.area_id AS province_id, p.area_name AS province, a.risk_score, a.risk_category, a.confidence_level, "
    "a.data_quality_status, a.feature_values, a.contributing_factors, a.data_kind, "
    "(SELECT count(*) FROM recommendations r WHERE r.assessment_id = a.assessment_id) AS n_recommendations "
    "FROM risk_assessments a JOIN geographic_areas s ON s.area_id = a.area_id "
    "JOIN geographic_areas d ON d.area_id = s.parent_area_id JOIN geographic_areas p ON p.area_id = d.parent_area_id "
    "WHERE a.run_id = :run"
)


def _rows(db: Session, run_id: int) -> list[dict]:
    return [dict(r) for r in db.execute(text(_BASE_SQL), {"run": run_id}).mappings()]


def _slim(r: dict) -> dict:
    fv = r.get("feature_values") or {}
    top = next((f for f in (r.get("contributing_factors") or []) if f.get("contribution", 0) > 0), None)
    return {
        "assessment_id": r["assessment_id"], "area_id": r["area_id"], "area_name": r["area_name"],
        "district_id": r["district_id"], "district": r["district"], "province_id": r["province_id"], "province": r["province"],
        "risk_score": r["risk_score"], "risk_category": r["risk_category"], "confidence_level": r["confidence_level"],
        "data_quality_status": r["data_quality_status"], "data_kind": r["data_kind"],
        "forecast_72h_mm": fv.get("forecast_72h_mm"), "observed_7d_mm": fv.get("observed_7d_mm"),
        "top_factor": None if top is None else f"{top['label']}: {top['value_text']}",
        "n_recommendations": r["n_recommendations"],
    }


@router.get("/assessments/runs")
def runs(mode: str | None = None, limit: int = 50, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    q = select(AssessmentRun).order_by(AssessmentRun.issue_date.desc(), AssessmentRun.run_id.desc()).limit(min(limit, 500))
    if mode:
        q = q.where(AssessmentRun.mode == mode)
    return [run_out(r) for r in db.scalars(q)]


class RunIn(BaseModel):
    issue_date: date
    mode: str = "operational"


@router.post("/assessments/runs", status_code=201)
def create_run(body: RunIn, tasks: BackgroundTasks, db: Session = Depends(get_db), user: User = Depends(require("run_assessment"))):
    if body.mode not in ("operational", "backtest"):
        raise HTTPException(422, "mode must be operational or backtest")
    try:
        run = run_assessments(db, [body.issue_date], mode=body.mode, user_id=user.user_id)[0]
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    audit(db, user, "assessment_run", "assessment_run", run.run_id, {"issue_date": str(body.issue_date), "mode": body.mode})
    db.commit()
    tasks.add_task(deliver_pending)
    return run_out(run)


@router.get("/assessments/map")
def assessment_map(run_id: int | None = None, level: str = Query("sector", pattern="^(sector|district|province)$"),
                   db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """Risk category per area for one run. Districts and provinces show their highest sector category."""
    run = get_run(db, run_id)
    rows = [_slim(r) for r in _rows(db, run.run_id)]
    if level == "sector":
        return {"run": run_out(run), "level": level, "areas": rows}
    key = "district_id" if level == "district" else "province_id"
    name = "district" if level == "district" else "province"
    df = pd.DataFrame(rows)
    out = []
    for aid, g in df.groupby(key):
        ranked = g.assign(rank=g.risk_category.map(CATEGORY_RANK)).sort_values(["rank", "risk_score"], ascending=False)
        worst = ranked.iloc[0]
        counts = g.risk_category.value_counts().to_dict()
        out.append({
            "area_id": int(aid), "area_name": worst[name], "risk_category": worst.risk_category,
            "risk_score": None if pd.isna(worst.risk_score) else float(worst.risk_score),
            "worst_sector": worst.area_name, "worst_assessment_id": int(worst.assessment_id),
            "category_counts": {k: int(v) for k, v in counts.items()}, "n_sectors": int(len(g)),
            "insufficient_sectors": int(counts.get("Insufficient Data", 0)),
        })
    return {"run": run_out(run), "level": level, "areas": out}


@router.get("/assessments")
def list_assessments(run_id: int | None = None, province_id: int | None = None, district_id: int | None = None,
                     sector_id: int | None = None, category: list[str] | None = Query(None),
                     data_quality: str | None = None, sort: str = "risk", limit: int = 500,
                     db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """Filterable assessment table (FR-035)."""
    run = get_run(db, run_id)
    rows = [_slim(r) for r in _rows(db, run.run_id)]
    if province_id:
        rows = [r for r in rows if r["province_id"] == province_id]
    if district_id:
        rows = [r for r in rows if r["district_id"] == district_id]
    if sector_id:
        rows = [r for r in rows if r["area_id"] == sector_id]
    if category:
        rows = [r for r in rows if r["risk_category"] in category]
    if data_quality:
        rows = [r for r in rows if r["data_quality_status"] == data_quality]
    if sort == "name":
        rows.sort(key=lambda r: (r["district"], r["area_name"]))
    else:
        rows.sort(key=lambda r: (CATEGORY_RANK[r["risk_category"]], r["risk_score"] or 0), reverse=True)
    return {"run": run_out(run), "total": len(rows), "items": rows[: min(limit, 1000)]}


def _rec_out(r) -> dict:
    return {
        "recommendation_id": r.recommendation_id, "rule_id": r.rule_id, "recommendation_text": r.recommendation_text,
        "generated_text": r.generated_text, "edited": r.recommendation_text != r.generated_text,
        "rationale": r.rationale, "category": r.recommendation_category, "priority": r.priority,
        "rule_approval_status": r.rule_approval_status, "review_status": r.review_status,
        "reviewed_by": r.reviewer.full_name if r.reviewer else None, "reviewed_at": r.reviewed_at,
        "review_note": r.review_note, "created_at": r.created_at,
    }


@router.get("/assessments/{assessment_id}")
def assessment_detail(assessment_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    a = db.get(RiskAssessment, assessment_id)
    if a is None:
        raise HTTPException(404, "Assessment not found")
    detailed = can(user, "view_details")
    if detailed:
        check_area_scope(db, user, a.area_id)
    s: GeographicArea = a.area
    d = s.parent
    p = d.parent if d else None
    issue = a.run.issue_date
    base = {
        "assessment_id": a.assessment_id, "run": run_out(a.run),
        "area": {"area_id": s.area_id, "area_name": s.area_name, "code": s.code, "level": s.administrative_level},
        "district": {"area_id": d.area_id, "area_name": d.area_name} if d else None,
        "province": {"area_id": p.area_id, "area_name": p.area_name} if p else None,
        "assessment_time": a.assessment_time, "valid_from": a.valid_from, "valid_to": a.valid_to,
        "risk_category": a.risk_category, "data_quality_status": a.data_quality_status, "data_kind": a.data_kind,
        "model_version": a.model_version,
    }
    if not detailed:
        return {**base, "restricted": True}

    ids = [s.area_id]
    series = rf.area_series(db, ids, None, a.valid_to)
    fv = a.feature_values or {}
    hist72 = rf.historical_comparison(series, a.valid_to, 3, value=fv.get("forecast_72h_mm"))
    hist30 = rf.historical_comparison(series, issue, 30)
    recent = series[series.date >= pd.Timestamp(issue - timedelta(days=44))]
    fc = rf.forecast_series(db, ids, issue - timedelta(days=44), issue)

    observed_window = None
    impacts = []
    if series.date.max() >= pd.Timestamp(a.valid_to):
        observed_window = rf.accumulation(series, a.valid_to, 3)
        impacts = [dict(r) for r in db.execute(text(
            "SELECT report_id, (event_time AT TIME ZONE 'UTC')::date AS date, impact_category, severity, description, "
            "verification_status, data_kind FROM impact_reports WHERE area_id = :a "
            "AND (event_time AT TIME ZONE 'UTC')::date BETWEEN :s AND :e ORDER BY event_time"
        ), {"a": s.area_id, "s": a.valid_from, "e": a.valid_to}).mappings()]

    obs24 = series[series.date == pd.Timestamp(issue)].rainfall_mm
    thresholds = rf.threshold_checks(db, {72: fv.get("forecast_72h_mm"),
                                          24: None if obs24.empty or obs24.isna().all() else float(obs24.iloc[0])})
    for t in thresholds:
        t["applies_to"] = "forecast for the window" if t["hours"] == 72 else "observed on the issue date"

    neighbours = [dict(r) for r in db.execute(text(
        "SELECT b.area_id, g.area_name, b.risk_category, b.risk_score, b.assessment_id FROM risk_assessments b "
        "JOIN geographic_areas g ON g.area_id = b.area_id WHERE b.run_id = :run AND b.area_id <> :a "
        "AND ST_Touches(g.geometry, (SELECT geometry FROM geographic_areas WHERE area_id = :a)) ORDER BY b.risk_score DESC NULLS LAST"
    ), {"run": a.run_id, "a": s.area_id}).mappings()]

    return {
        **base,
        "risk_score": a.risk_score,
        "confidence_level": a.confidence_level,
        "confidence": a.confidence_information,
        "contributing_factors": a.contributing_factors,
        "feature_values": fv,
        "feature_info": FEATURE_INFO,
        "unavailable_inputs": UNAVAILABLE_FEATURES,
        "impact_summary": a.impact_summary,
        "recommendations": [_rec_out(r) for r in sorted(a.recommendations, key=lambda r: r.priority)]
        if can(user, "view_recommendations") else [],
        "rainfall": {
            "recent_observed": [{"date": d.date(), "rainfall_mm": None if r != r else round(r, 1), "data_kind": k}
                                for d, r, k in zip(recent.date, recent.rainfall_mm, recent.data_kind)],
            "recent_forecasts": [{"issue_date": d, "rainfall_mm": None if v != v else round(v, 1)}
                                 for d, v in zip(fc.issue_date, fc.forecast_72h_mm)],
            "forecast_vs_history": hist72,
            "last_30_days_vs_history": hist30,
            "thresholds": thresholds,
        },
        "outcome": {"observed_window": observed_window, "impacts_reported": impacts} if observed_window else None,
        "neighbours": neighbours,
    }


@router.get("/assessments/{assessment_id}/sensitivity")
def assessment_sensitivity(assessment_id: int, db: Session = Depends(get_db), user: User = Depends(require("view_details"))):
    """How this sector's likelihood responds to more or less forecast rain."""
    a = db.get(RiskAssessment, assessment_id)
    if a is None:
        raise HTTPException(404, "Assessment not found")
    check_area_scope(db, user, a.area_id)
    return sensitivity(db, a)


@router.get("/assessments/area/{area_id}/history")
def area_history(area_id: int, days: int = Query(90, ge=7, le=730), db: Session = Depends(get_db),
                 user: User = Depends(require("view_details"))):
    """Past assessments for one sector next to what was later observed (FR-036)."""
    check_area_scope(db, user, area_id)
    rows = [dict(r) for r in db.execute(text(
        "SELECT r.issue_date, r.mode, a.assessment_id, a.risk_score, a.risk_category, "
        "a.feature_values->>'forecast_72h_mm' AS forecast_72h_mm FROM risk_assessments a "
        "JOIN assessment_runs r ON r.run_id = a.run_id WHERE a.area_id = :a AND r.status='completed' "
        "AND r.issue_date >= (SELECT max(issue_date) FROM assessment_runs) - :d ORDER BY r.issue_date, r.run_id"
    ), {"a": area_id, "d": days}).mappings()]
    if not rows:
        return {"assessments": [], "observed": [], "impacts": []}
    start = rows[0]["issue_date"] - timedelta(days=3)
    end = rows[-1]["issue_date"] + timedelta(days=3)
    ids = sector_ids_for(db, area_id)
    s = rf.area_series(db, ids, start, end)
    imp = [dict(r) for r in db.execute(text(
        "SELECT (event_time AT TIME ZONE 'UTC')::date AS date, impact_category, severity, data_kind FROM impact_reports "
        "WHERE area_id = ANY(:ids) AND (event_time AT TIME ZONE 'UTC')::date BETWEEN :s AND :e"
    ), {"ids": ids, "s": start, "e": end}).mappings()]
    return {
        "assessments": rows,
        "observed": [{"date": d.date(), "rainfall_mm": None if r != r else round(r, 1)} for d, r in zip(s.date, s.rainfall_mm)],
        "impacts": imp,
    }


# ------------------------------------------------------------------- history (FR-041)


@router.get("/history/compare")
def history_compare(issue_date: date, db: Session = Depends(get_db), _: User = Depends(require("view_details"))):
    """One past run next to the rainfall and impacts that were later observed."""
    run = db.scalar(select(AssessmentRun).where(AssessmentRun.issue_date == issue_date, AssessmentRun.status == "completed")
                    .order_by(AssessmentRun.mode.desc(), AssessmentRun.run_id.desc()))
    if run is None:
        raise HTTPException(404, "No assessment run for that date")
    rows = [_slim(r) for r in _rows(db, run.run_id)]
    obs = {r.area_id: r.total for r in db.execute(text(
        "SELECT area_id, CASE WHEN count(rainfall_mm) = 3 THEN sum(rainfall_mm) END AS total FROM area_rainfall_daily "
        "WHERE date BETWEEN :s AND :e GROUP BY area_id"), {"s": run.valid_from, "e": run.valid_to})}
    imp: dict[int, list] = {}
    for r in db.execute(text(
        "SELECT area_id, impact_category, severity FROM impact_reports WHERE (event_time AT TIME ZONE 'UTC')::date BETWEEN :s AND :e"
    ), {"s": run.valid_from, "e": run.valid_to}):
        imp.setdefault(r.area_id, []).append({"category": r.impact_category, "severity": r.severity})
    window_observed = bool(obs)
    for r in rows:
        r["observed_72h_mm"] = None if obs.get(r["area_id"]) is None else round(obs[r["area_id"]], 1)
        r["impacts"] = imp.get(r["area_id"], [])

    def score(level: str) -> dict:
        cut = CATEGORY_RANK[level]
        assessed = [r for r in rows if r["risk_category"] != "Insufficient Data"]
        hit = sum(1 for r in assessed if CATEGORY_RANK[r["risk_category"]] >= cut and r["impacts"])
        fa = sum(1 for r in assessed if CATEGORY_RANK[r["risk_category"]] >= cut and not r["impacts"])
        miss = sum(1 for r in assessed if CATEGORY_RANK[r["risk_category"]] < cut and r["impacts"])
        return {"hits": hit, "false_alarms": fa, "misses": miss,
                "unassessed_with_impacts": sum(1 for r in rows if r["risk_category"] == "Insufficient Data" and r["impacts"])}

    return {"run": run_out(run), "window_observed": window_observed, "areas": rows,
            "verification": {"High+": score("High"), "Moderate+": score("Moderate")}}


@router.get("/history/verification")
def history_verification(days: int = Query(60, ge=7, le=730), db: Session = Depends(get_db),
                         _: User = Depends(require("view_details"))):
    """Daily hits / misses / false alarms across recent runs whose window has been observed."""
    rows = db.execute(text(
        "WITH runs AS (SELECT DISTINCT ON (issue_date) run_id, issue_date, valid_from, valid_to FROM assessment_runs "
        "  WHERE status='completed' AND valid_to <= (SELECT max(date) FROM area_rainfall_daily) "
        "  AND issue_date >= (SELECT max(issue_date) FROM assessment_runs) - :d ORDER BY issue_date, mode DESC, run_id DESC), "
        "hit AS (SELECT DISTINCT r.run_id, i.area_id FROM runs r JOIN impact_reports i "
        "  ON i.event_time >= r.valid_from AND i.event_time < r.valid_to + 1) "
        "SELECT r.issue_date, a.risk_category, (h.area_id IS NOT NULL) AS impact "
        "FROM runs r JOIN risk_assessments a ON a.run_id = r.run_id "
        "LEFT JOIN hit h ON h.run_id = r.run_id AND h.area_id = a.area_id"
    ), {"d": days}).all()
    df = pd.DataFrame(rows, columns=["issue_date", "category", "impact"])
    if df.empty:
        return {"days": []}
    df["rank"] = df.category.map(CATEGORY_RANK)
    out = []
    for d, g in df.groupby("issue_date"):
        hi = g["rank"] >= 2
        mod = g["rank"] >= 1
        out.append({
            "issue_date": d, "sectors_with_impacts": int(g.impact.sum()),
            "high_hits": int((hi & g.impact).sum()), "high_false_alarms": int((hi & ~g.impact).sum()),
            "moderate_hits": int((mod & g.impact).sum()), "missed": int((~mod & (g["rank"] >= 0) & g.impact).sum()),
            "insufficient_with_impacts": int(((g["rank"] < 0) & g.impact).sum()),
        })
    tot_imp = sum(o["sectors_with_impacts"] for o in out)
    return {"days": out, "totals": {
        "sectors_with_impacts": tot_imp,
        "detected_moderate_plus": sum(o["moderate_hits"] for o in out),
        "detected_high_plus": sum(o["high_hits"] for o in out),
        "high_false_alarms": sum(o["high_false_alarms"] for o in out),
    }}
