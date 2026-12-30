"""Model monitoring: input drift, live performance, and how much real-world evidence exists."""

from __future__ import annotations


import numpy as np
import pandas as pd
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..models import ModelVersion

MIN_REAL_EVENTS = 30
MIN_EVENTS_FOR_ALERT = 10


# ------------------------------------------------------------------------------ input drift


def _shares(x: np.ndarray, edges: list[float]) -> np.ndarray:
    return np.bincount(np.searchsorted(edges, x, side="right"), minlength=len(edges) + 1) / max(len(x), 1)


def psi(expected: np.ndarray, actual: np.ndarray) -> float:
    """Population stability index: 0 means the same distribution."""
    e, a = np.clip(expected, 1e-3, None), np.clip(actual, 1e-3, None)
    e, a = e / e.sum(), a / a.sum()
    return float(((a - e) * np.log(a / e)).sum())


def reference_distribution(tr: pd.DataFrame, features: list[str]) -> dict:
    """Per calendar month: bin edges, training shares, and the PSI that ordinary past months reached.

    Rain is seasonal and any single month differs from the average, so a fixed PSI limit would always raise an
    alarm. The limit is the 95th percentile of what individual training months showed.
    """
    month, block = tr.issue_date.dt.month, tr.issue_date.dt.strftime("%Y-%m")
    out: dict = {}
    for f in features:
        out[f] = {}
        for m in range(1, 13):
            sel = (month == m) & tr[f].notna()
            x = tr.loc[sel, f].to_numpy(float)
            if len(x) < 500:
                continue
            edges = sorted({round(float(q), 3) for q in np.percentile(x, range(10, 100, 10))})
            exp = _shares(x, edges)
            past = [psi(exp, _shares(g.to_numpy(float), edges)) for _, g in tr.loc[sel, f].groupby(block[sel])]
            out[f][str(m)] = {"edges": edges, "shares": exp.round(4).tolist(), "usual_max_psi": round(float(np.percentile(past, 95)), 3)}
    return out


def drift(reference: dict, recent: pd.DataFrame) -> list[dict]:
    """``recent`` needs a month column and one column per feature. The month with the most rows is compared."""
    out = []
    if recent.empty:
        return out
    m = int(recent.month.mode().iloc[0])
    for f, by_month in reference.items():
        ref = by_month.get(str(m))
        x = pd.to_numeric(recent.loc[recent.month == m, f], errors="coerce").dropna().to_numpy(float) if f in recent else np.array([])
        if not ref or len(x) < 200:
            continue
        v = psi(np.array(ref["shares"]), _shares(x, ref["edges"]))
        out.append({"feature": f, "month": m, "n": len(x), "psi": round(v, 3), "usual_max_psi": ref["usual_max_psi"],
                    "status": "unusual" if v > ref["usual_max_psi"] else "normal", "recent_mean": round(float(x.mean()), 1)})
    return out


def input_drift(db: Session, model: ModelVersion, days: int = 30) -> dict:
    ref = (model.evaluation_metrics or {}).get("reference_distribution")
    if not ref:
        return {"status": "not_available", "note": "This version was trained before monitoring existed. Retrain to enable drift checks."}
    cols = ", ".join(f"(a.feature_values->>'{f}')::float AS {f}" for f in ref)
    recent = pd.read_sql(text(
        f"SELECT EXTRACT(month FROM r.issue_date)::int AS month, {cols} FROM risk_assessments a JOIN "
        "(SELECT DISTINCT ON (issue_date) run_id, issue_date FROM assessment_runs WHERE status='completed' "
        " AND issue_date > (SELECT max(issue_date) FROM assessment_runs WHERE status='completed') - :d "
        " ORDER BY issue_date, run_id DESC) r ON r.run_id = a.run_id"), db.connection(), params={"d": days})
    items = drift(ref, recent)
    if not items:
        return {"status": "not_enough_data", "features": [],
                "note": "Recent assessments do not hold enough values for these inputs yet."}
    return {"status": "unusual" if any(i["status"] == "unusual" for i in items) else "normal", "features": items, "days": days,
            "note": "Unusual means the input is outside what 95% of past months showed for this time of year. "
                    "An exceptional season does this too: check the weather before blaming the model."}


# ------------------------------------------------------------------------- live performance


def live_performance(db: Session, model: ModelVersion, days: int = 60, high_cut: float = 0.10, real_only: bool = False) -> dict:
    """Assessments whose 72 h window has passed against the impacts that were reported."""
    label = "AND i.data_kind = 'reported' AND i.verification_status = 'verified'" if real_only else ""
    df = pd.read_sql(text(
        "WITH runs AS (SELECT DISTINCT ON (issue_date) run_id, issue_date, valid_from, valid_to FROM assessment_runs "
        " WHERE status='completed' AND model_id = :m AND valid_to <= (SELECT max(date) FROM area_rainfall_daily) "
        " AND (:real OR issue_date > (SELECT max(issue_date) FROM assessment_runs) - :d) ORDER BY issue_date, run_id DESC) "
        "SELECT r.issue_date, a.risk_score AS p, EXISTS (SELECT 1 FROM impact_reports i WHERE i.area_id = a.area_id "
        f" AND i.event_time >= r.valid_from AND i.event_time < r.valid_to + 1 {label}) AS y "
        "FROM runs r JOIN risk_assessments a ON a.run_id = r.run_id WHERE a.risk_score IS NOT NULL"),
        db.connection(), params={"d": days, "m": model.model_id, "real": real_only})
    if df.empty:
        return {"status": "not_enough_data", "events": 0, "note": "No completed assessment windows for this model version yet."}
    y, p = df.y.to_numpy(bool), df.p.to_numpy(float)
    events, expected, flagged = int(y.sum()), float(p.sum()), p >= high_cut
    out = {
        "period": [str(df.issue_date.min()), str(df.issue_date.max())], "assessments": len(df), "events": events,
        "expected_events": round(expected, 1), "calibration_ratio": round(events / expected, 2) if expected else None,
        "brier": round(float(((p - y) ** 2).mean()), 5), "recall_high": round(float(flagged[y].mean()), 3) if events else None,
        "precision_high": round(float(y[flagged].mean()), 3) if flagged.any() else None,
    }
    if events < MIN_EVENTS_FOR_ALERT:
        return {**out, "status": "not_enough_data", "note": f"Fewer than {MIN_EVENTS_FOR_ALERT} events: too few to judge performance."}
    test = (model.evaluation_metrics or {}).get("test", {}).get(model.algorithm, {}).get("at_threshold", {}).get("High+", {})
    out["test_recall_high"] = test.get("recall")
    problems = []
    if not 0.5 <= out["calibration_ratio"] <= 2:
        problems.append(f"{events} impact windows occurred where the model expected about {expected:.0f}.")
    if test.get("recall") and out["recall_high"] < 0.7 * test["recall"]:
        problems.append("Recall at High is well below the level measured in testing.")
    return {**out, "status": "review" if problems else "ok", "problems": problems}


# ---------------------------------------------------------------------- real-world evidence


def real_world_validation(db: Session, model: ModelVersion) -> dict:
    """Skill on verified, non-simulated events. Reports what is missing instead of a number until there is enough."""
    n = dict(db.execute(text(
        "SELECT count(*) FILTER (WHERE data_kind='reported' AND verification_status='verified') AS verified_impacts, "
        "count(*) FILTER (WHERE data_kind='reported' AND verification_status<>'verified') AS unverified_impacts "
        "FROM impact_reports")).mappings().one())
    days = db.execute(text("SELECT count(DISTINCT date) FROM rainfall_products")).scalar()
    kinds = set(db.scalars(text("SELECT DISTINCT data_kind FROM weather_forecasts WHERE issue_time > "
                                "(SELECT max(issue_time) FROM weather_forecasts) - interval '30 days'")))
    checks = [
        {"label": "Real rainfall record", "ok": days >= 5 * 365, "detail": f"{days:,} days of real rainfall products stored (5 years needed)"},
        {"label": "Real forecasts", "ok": bool(kinds) and "simulated" not in kinds,
         "detail": "Recent forecasts are " + (", ".join(sorted(kinds)) or "missing")},
        {"label": "Verified impact records", "ok": n["verified_impacts"] >= MIN_REAL_EVENTS,
         "detail": f"{n['verified_impacts']} verified real event(s) ({MIN_REAL_EVENTS} needed), {n['unverified_impacts']} unverified"},
        {"label": "Model trained on real data", "ok": not model.trained_on_simulated_data,
         "detail": "Trained on simulated data" if model.trained_on_simulated_data else "Trained on real data"},
    ]
    ready = all(c["ok"] for c in checks)
    return {"status": "ready" if ready else "insufficient_evidence", "checks": checks,
            "metrics": live_performance(db, model, real_only=True) if ready else None,
            "note": "No skill figure for real events is shown until every condition holds."}


def simulation_realism(db: Session) -> dict:
    """Mean monthly rainfall of the simulated series against CHIRPS over the same days."""
    rows = [dict(r) for r in db.execute(text(
        "WITH c AS (SELECT EXTRACT(year FROM date)::int AS y, EXTRACT(month FROM date)::int AS m, avg(rainfall_mm) AS v, "
        " count(DISTINCT date) AS days FROM rainfall_products WHERE product='chirps_v3' GROUP BY 1, 2), "
        "s AS (SELECT EXTRACT(year FROM date)::int AS y, EXTRACT(month FROM date)::int AS m, avg(rainfall_mm) AS v "
        " FROM area_rainfall_daily WHERE data_kind='simulated' AND date >= (SELECT min(date) FROM rainfall_products) GROUP BY 1, 2) "
        "SELECT c.m AS month, avg(c.v) * 30.4 AS chirps_mm, avg(s.v) * 30.4 AS simulated_mm, count(*) AS years "
        "FROM c JOIN s USING (y, m) WHERE c.days >= 25 GROUP BY c.m ORDER BY c.m")).mappings()]
    out = [{**r, "chirps_mm": round(r["chirps_mm"], 1), "simulated_mm": round(r["simulated_mm"], 1)} for r in rows]
    if len(out) < 12:
        return {"status": "insufficient_history", "months": out}
    c, s = np.array([r["chirps_mm"] for r in out]), np.array([r["simulated_mm"] for r in out])
    return {"status": "ok", "months": out, "annual_chirps_mm": round(float(c.sum())), "annual_simulated_mm": round(float(s.sum())),
            "seasonal_correlation": round(float(np.corrcoef(c, s)[0, 1]), 2)}


