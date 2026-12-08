from datetime import date, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import AssessmentRun, DataImport, Notification, User
from ..security import can, get_current_user
from .common import latest_run, run_out

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/summary")
def summary(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    s = get_settings()
    today = date.fromisoformat(s.reference_date)
    run = latest_run(db)

    # ---- data availability (FR-032, NFR-006)
    obs = db.execute(text(
        "SELECT max(date) AS latest, string_agg(DISTINCT data_kind, ',') AS kinds FROM area_rainfall_daily WHERE date > :d"
    ), {"d": today - timedelta(days=30)}).mappings().first()
    cov = db.execute(text(
        "SELECT count(rainfall_mm)::float / NULLIF(count(*), 0) FROM area_rainfall_daily WHERE date > :d"
    ), {"d": today - timedelta(days=7)}).scalar()
    fc = db.execute(text(
        "SELECT max(issue_time) AS latest, string_agg(DISTINCT data_kind, ',') AS kinds, "
        "count(DISTINCT area_id) FILTER (WHERE issue_time >= CAST(:d AS timestamptz)) AS areas_today "
        "FROM weather_forecasts WHERE issue_time >= CAST(:d AS timestamptz) - interval '30 days'"
    ), {"d": f"{today} 00:00:00+00"}).mappings().first()
    n_sectors = db.execute(text("SELECT count(*) FROM geographic_areas WHERE administrative_level='sector'")).scalar()
    last_ok = db.scalar(select(DataImport).where(DataImport.status.in_(["success", "partial"])).order_by(DataImport.finished_at.desc()))
    last_fail = db.scalar(select(DataImport).where(DataImport.status == "failed").order_by(DataImport.finished_at.desc()))

    # ---- national rainfall (last 30 days, area-weighted)
    nat = db.execute(text(
        "SELECT r.date, SUM(r.rainfall_mm * e.area_km2) / NULLIF(SUM(CASE WHEN r.rainfall_mm IS NOT NULL THEN e.area_km2 END), 0) AS mm, "
        "MAX(r.rainfall_mm) AS max_mm FROM area_rainfall_daily r JOIN exposure_features e ON e.area_id = r.area_id "
        "WHERE r.date > :d GROUP BY r.date ORDER BY r.date"
    ), {"d": today - timedelta(days=30)}).mappings().all()

    attention, warnings, districts = [], [], []
    if run:
        attention = [dict(r) for r in db.execute(text(
            "SELECT a.assessment_id, a.area_id, s.area_name, d.area_name AS district, p.area_name AS province, a.risk_category, "
            "a.risk_score, a.confidence_level, a.feature_values->>'forecast_72h_mm' AS forecast_72h_mm, "
            "(SELECT count(*) FROM recommendations r WHERE r.assessment_id = a.assessment_id AND r.review_status = 'pending') AS pending_recs "
            "FROM risk_assessments a JOIN geographic_areas s ON s.area_id = a.area_id JOIN geographic_areas d ON d.area_id = s.parent_area_id "
            "JOIN geographic_areas p ON p.area_id = d.parent_area_id WHERE a.run_id = :r AND a.risk_category IN ('High', 'Very High') "
            "ORDER BY a.risk_score DESC LIMIT 12"
        ), {"r": run.run_id}).mappings()]
        ins = db.execute(text(
            "SELECT d.area_name AS district, count(*) AS n, min(a.confidence_information->'reasons'->>0) AS reason "
            "FROM risk_assessments a JOIN geographic_areas s ON s.area_id = a.area_id JOIN geographic_areas d ON d.area_id = s.parent_area_id "
            "WHERE a.run_id = :r AND a.risk_category = 'Insufficient Data' GROUP BY d.area_name ORDER BY n DESC"
        ), {"r": run.run_id}).mappings().all()
        for i in ins:
            warnings.append({"level": "warning", "title": f"{i['n']} sector(s) in {i['district']} could not be assessed",
                             "detail": f"{i['reason']} These areas are shown as Insufficient Data, not as Low risk."})
        districts = [dict(r) for r in db.execute(text(
            "SELECT d.area_id, d.area_name AS district, "
            "count(*) FILTER (WHERE a.risk_category = 'Very High') AS very_high, "
            "count(*) FILTER (WHERE a.risk_category = 'High') AS high, "
            "count(*) FILTER (WHERE a.risk_category = 'Moderate') AS moderate, "
            "count(*) FILTER (WHERE a.risk_category = 'Insufficient Data') AS insufficient, count(*) AS sectors "
            "FROM risk_assessments a JOIN geographic_areas s ON s.area_id = a.area_id JOIN geographic_areas d ON d.area_id = s.parent_area_id "
            "WHERE a.run_id = :r GROUP BY d.area_id, d.area_name "
            "ORDER BY very_high DESC, high DESC, moderate DESC LIMIT 10"
        ), {"r": run.run_id}).mappings()]
        age = run_out(run)
        if age["is_stale"]:
            warnings.insert(0, {"level": "error", "title": "The latest assessment is out of date",
                                "detail": f"Issued {run.issue_date:%d %b %Y} ({age['age_hours']:.0f} h ago). Run a new assessment."})
    if obs["latest"] and obs["latest"] < today - timedelta(days=1):
        warnings.append({"level": "warning", "title": "Rainfall observations are not up to date",
                         "detail": f"Latest observed day is {obs['latest']:%d %b %Y}."})
    if (fc["areas_today"] or 0) < n_sectors:
        warnings.append({"level": "warning", "title": "Forecast coverage incomplete",
                         "detail": f"72 h forecasts issued today cover {fc['areas_today'] or 0} of {n_sectors} sectors."})
    if last_fail and (not last_ok or last_fail.finished_at > last_ok.finished_at):
        warnings.append({"level": "error", "title": "The most recent data import failed",
                         "detail": f"{last_fail.filename}: {last_fail.error_message or 'see Data management'}"})
    if s.demo_mode:
        warnings.append({"level": "info", "title": "Demonstration data",
                         "detail": "Rainfall, forecasts and impact records are simulated. Boundaries, terrain and population are real public datasets."})

    recent_runs = [run_out(r) for r in db.scalars(
        select(AssessmentRun).where(AssessmentRun.status == "completed").order_by(AssessmentRun.issue_date.desc(),
                                                                                  AssessmentRun.run_id.desc()).limit(7))]
    notes = [{"notification_id": n.notification_id, "title": n.title, "priority": n.priority, "status": n.status,
              "created_at": n.created_at, "assessment_id": n.assessment_id}
             for n in db.scalars(select(Notification).where(Notification.user_id == user.user_id)
                                 .order_by(Notification.created_at.desc()).limit(5))]
    pending = db.execute(text(
        "SELECT count(*) FROM recommendations r JOIN risk_assessments a ON a.assessment_id = r.assessment_id "
        "WHERE a.run_id = :r AND r.review_status = 'pending'"), {"r": run.run_id if run else -1}).scalar() \
        if can(user, "view_recommendations") else None

    return {
        "today": today, "demo_mode": s.demo_mode,
        "latest_run": run_out(run) if run else None,
        "data_availability": {
            "latest_observation_date": obs["latest"], "observation_kinds": obs["kinds"],
            "observation_coverage_7d": None if cov is None else round(cov, 3),
            "latest_forecast_issue": fc["latest"], "forecast_kinds": fc["kinds"],
            "forecast_sectors_today": fc["areas_today"], "sectors": n_sectors,
            "last_successful_import": None if not last_ok else {"filename": last_ok.filename, "at": last_ok.finished_at},
            "last_failed_import": None if not last_fail else {"filename": last_fail.filename, "at": last_fail.finished_at},
        },
        "national_rainfall": [{"date": r["date"], "mean_mm": None if r["mm"] is None else round(r["mm"], 1),
                               "max_mm": r["max_mm"]} for r in nat],
        "attention": attention,
        "districts": districts,
        "warnings": warnings,
        "recent_runs": recent_runs,
        "notifications": notes,
        "pending_recommendations": pending,
    }
