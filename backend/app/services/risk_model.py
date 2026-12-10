"""Module C: rainfall-impact risk model (training, evaluation, prediction, explanation)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import xgboost as xgb
import yaml
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    confusion_matrix,
    f1_score,
    log_loss,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import GeographicArea, ModelVersion
from .features import FEATURES, MONOTONE, UNAVAILABLE_FEATURES, WINDOW_DAYS, feature_matrix, impact_labels, load_cube

TARGET_DEFINITION = (
    "Probability that at least one significant rainfall-related impact (flooding, urban flooding, "
    "landslide or infrastructure damage) is reported in a sector during the 72 hours after the "
    "issue date, given the 72 h rainfall forecast, observed rainfall before the issue date, terrain "
    "and population exposure."
)


def risk_config() -> dict:
    return yaml.safe_load((get_settings().rules_dir / "risk_config.yaml").read_text(encoding="utf-8"))


def categorize(p: float | None, cfg: dict | None = None) -> str:
    if p is None or np.isnan(p):
        return "Insufficient Data"
    cats = (cfg or risk_config())["risk_categories"]
    name = cats[0]["name"]
    for c in cats:
        if p >= c["min_probability"]:
            name = c["name"]
    return name


@dataclass
class LoadedModel:
    record: ModelVersion
    estimator: object
    algorithm: str
    features: list[str]
    median: dict

    def _x(self, X: pd.DataFrame) -> pd.DataFrame:
        Xf = X[self.features]
        return Xf if self.algorithm == "xgboost" else Xf.fillna(self.median)

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        return self.estimator.predict_proba(self._x(X))[:, 1]

    def contributions(self, X: pd.DataFrame) -> np.ndarray:
        """Per-feature contributions to the log-odds, shape [n, n_features]."""
        Xf = self._x(X)
        if self.algorithm == "xgboost":
            booster = self.estimator.get_booster()
            contrib = booster.predict(xgb.DMatrix(Xf, missing=np.nan), pred_contribs=True)
            return contrib[:, :-1]
        scaler = self.estimator.named_steps["standardscaler"]
        lr = self.estimator.named_steps["logisticregression"]
        z = (Xf.values - scaler.mean_) / scaler.scale_
        return z * lr.coef_[0]


_cache: dict[int, LoadedModel] = {}


def artifact_file(stored: str) -> Path:
    """Resolve a stored artifact path: a file name inside the model store (older rows hold a full path)."""
    p = Path(stored)
    return p if p.is_absolute() and p.exists() else get_settings().model_store / p.name


def load_active_model(db: Session) -> LoadedModel | None:
    rec = db.scalar(select(ModelVersion).where(ModelVersion.deployment_status == "active").order_by(ModelVersion.created_at.desc()))
    if rec is None:
        return None
    if rec.model_id not in _cache:
        path = artifact_file(rec.artifact_path)
        if not path.exists():  # e.g. a fresh container: restore the file from the database copy
            blob = db.scalar(select(ModelVersion.artifact_blob).where(ModelVersion.model_id == rec.model_id))
            if blob is None:
                raise FileNotFoundError(f"Model artifact {path.name} is missing and has no database copy")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(blob)
        bundle = joblib.load(path)
        _cache[rec.model_id] = LoadedModel(rec, bundle["estimator"], bundle["algorithm"], bundle["features"], bundle.get("train_median", {}))
    return _cache[rec.model_id]


# ------------------------------------------------------------------------- metrics


def _binary_metrics(y: np.ndarray, p: np.ndarray, threshold: float) -> dict:
    pred = p >= threshold
    tn, fp, fn, tp = confusion_matrix(y, pred, labels=[False, True]).ravel()
    return {
        "threshold": threshold,
        "precision": float(precision_score(y, pred, zero_division=0)),
        "recall": float(recall_score(y, pred, zero_division=0)),
        "f1": float(f1_score(y, pred, zero_division=0)),
        "false_alarm_ratio": float(fp / (fp + tp)) if (fp + tp) else None,
        "confusion_matrix": {"tp": int(tp), "fp": int(fp), "fn": int(fn), "tn": int(tn)},
    }


def evaluate(y: np.ndarray, p: np.ndarray, cfg: dict) -> dict:
    y = y.astype(bool)
    out = {
        "n": int(len(y)),
        "positives": int(y.sum()),
        "base_rate": float(y.mean()),
        "roc_auc": float(roc_auc_score(y, p)) if 0 < y.sum() < len(y) else None,
        "pr_auc": float(average_precision_score(y, p)) if y.sum() else None,
        "brier": float(brier_score_loss(y, p)),
        "log_loss": float(log_loss(y, np.clip(p, 1e-6, 1 - 1e-6), labels=[False, True])),
        "at_threshold": {},
    }
    for c in cfg["risk_categories"][1:]:
        out["at_threshold"][f"{c['name']}+"] = _binary_metrics(y, p, c["min_probability"])
    # reliability diagram: fixed bins aligned with the risk categories (most predictions are tiny,
    # so quantile bins would all sit near zero)
    bins = np.array([0, 0.005, 0.01, 0.03, 0.06, 0.1, 0.18, 0.25, 0.4, 0.6, 1.0 + 1e-9])
    idx = np.clip(np.digitize(p, bins[1:-1]), 0, len(bins) - 2)
    rel = []
    for b in range(len(bins) - 1):
        m = idx == b
        if m.sum():
            rel.append({"mean_predicted": float(p[m].mean()), "observed_rate": float(y[m].mean()), "n": int(m.sum())})
    out["reliability"] = rel
    return out


# ------------------------------------------------------------------------ training


def _training_frame(db: Session, step_days: int = 2):
    sectors = db.execute(
        select(GeographicArea.area_id, GeographicArea.parent_area_id).where(GeographicArea.administrative_level == "sector")
    ).all()
    sector_ids = [s.area_id for s in sectors]
    district_of = {s.area_id: s.parent_area_id for s in sectors}
    prov = dict(db.execute(text(
        "SELECT d.area_id, p.area_name FROM geographic_areas d JOIN geographic_areas p ON p.area_id = d.parent_area_id "
        "WHERE d.administrative_level = 'district'"
    )).all())
    exposure = pd.read_sql(text("SELECT * FROM exposure_features"), db.connection()).set_index("area_id")

    cube = load_cube(db, sector_ids)
    y = impact_labels(db, cube)
    valid_days = np.arange(30, len(cube.dates) - WINDOW_DAYS, step_days)
    return cube, y, exposure, valid_days, district_of, prov


def train_and_register(db: Session, version: str | None = None, activate: bool = True,
                       train_end: date = date(2021, 12, 31), val_end: date = date(2023, 12, 31)) -> ModelVersion:
    cfg = risk_config()
    cube, y, exposure, days, district_of, prov = _training_frame(db)

    X, _ = feature_matrix(cube, exposure, days, clim_base_end=train_end)
    X["y"] = y[X.issue_idx.values, np.searchsorted(cube.area_ids, X.area_id.values)]
    X["issue_date"] = cube.dates[X.issue_idx.values]
    X["province"] = X.area_id.map(lambda a: prov.get(district_of.get(a)))
    X = X[X.y.notna()]
    # rows with too little information are excluded from training, as they are in production
    X = X[X.forecast_72h_mm.notna() & X.observed_7d_mm.notna() & X.observed_30d_mm.notna()]
    X["y"] = X.y.astype(bool)

    tr = X[X.issue_date <= pd.Timestamp(train_end)]
    va = X[(X.issue_date > pd.Timestamp(train_end)) & (X.issue_date <= pd.Timestamp(val_end))]
    te = X[X.issue_date > pd.Timestamp(val_end)]

    pos_w = float((~tr.y).sum() / max(tr.y.sum(), 1))
    candidates = {
        "logistic_regression": make_pipeline(
            StandardScaler(), LogisticRegression(max_iter=2000, C=1.0)
        ),
        "xgboost": xgb.XGBClassifier(
            n_estimators=400, max_depth=4, learning_rate=0.05, subsample=0.8, colsample_bytree=0.8,
            min_child_weight=5, reg_lambda=2.0, eval_metric="aucpr", tree_method="hist", n_jobs=4,
            monotone_constraints="(" + ",".join(str(MONOTONE[f]) for f in FEATURES) + ")",
        ),
    }
    selection = {}
    fitted = {}
    for name, est in candidates.items():
        Xtr = tr[FEATURES].fillna(tr[FEATURES].median()) if name == "logistic_regression" else tr[FEATURES]
        est.fit(Xtr, tr.y)
        Xva = va[FEATURES].fillna(tr[FEATURES].median()) if name == "logistic_regression" else va[FEATURES]
        p = est.predict_proba(Xva)[:, 1]
        selection[name] = evaluate(va.y.values, p, cfg)
        fitted[name] = est
    # Physical-consistency gate: a model whose learned effect contradicts the expected direction
    # (e.g. more forecast rain lowering risk) produces misleading explanations and is not eligible.
    for name, est in fitted.items():
        if name == "logistic_regression":
            coef = est.named_steps["logisticregression"].coef_[0]
            bad = [f for f, c in zip(FEATURES, coef) if MONOTONE[f] * c < 0]
        else:
            bad = []  # enforced by monotone_constraints during training
        selection[name]["violates_expected_direction"] = bad
        selection[name]["eligible"] = not bad
    eligible = [k for k in selection if selection[k]["eligible"]] or list(selection)
    best = max(eligible, key=lambda k: selection[k]["pr_auc"] or 0)

    # held-out test (time) for every candidate, so the baseline comparison is reported
    test_metrics = {}
    for name, est in fitted.items():
        Xte = te[FEATURES].fillna(tr[FEATURES].median()) if name == "logistic_regression" else te[FEATURES]
        test_metrics[name] = evaluate(te.y.values, est.predict_proba(Xte)[:, 1], cfg)

    est = fitted[best]
    Xte = te[FEATURES].fillna(tr[FEATURES].median()) if best == "logistic_regression" else te[FEATURES]
    p_te = est.predict_proba(Xte)[:, 1]
    te = te.assign(p=p_te)

    by_province = {}
    for pv, g in te.groupby("province"):
        m = evaluate(g.y.values, g.p.values, cfg) if g.y.sum() else None
        by_province[pv] = None if m is None else {
            "positives": m["positives"], "roc_auc": m["roc_auc"], "pr_auc": m["pr_auc"],
            "recall_high": m["at_threshold"]["High+"]["recall"], "precision_high": m["at_threshold"]["High+"]["precision"],
        }
    te["fc_band"] = pd.cut(te.forecast_72h_mm, [-0.1, 10, 30, 60, 1e9], labels=["<10 mm", "10–30 mm", "30–60 mm", ">60 mm"])
    by_rain = {}
    for band, g in te.groupby("fc_band", observed=True):
        by_rain[str(band)] = {
            "n": int(len(g)), "positives": int(g.y.sum()), "mean_predicted": float(g.p.mean()),
            "observed_rate": float(g.y.mean()),
            "recall_high": float(((g.p >= cfg["risk_categories"][2]["min_probability"]) & g.y).sum() / g.y.sum()) if g.y.sum() else None,
        }

    # spatial generalisation: retrain without Western Province, test there (test period)
    spatial = None
    if best == "xgboost" and "Western Province" in set(te.province):
        sp = xgb.XGBClassifier(**candidates["xgboost"].get_params())
        trw = tr[tr.province != "Western Province"]
        sp.fit(trw[FEATURES], trw.y)
        tw = te[te.province == "Western Province"]
        if tw.y.sum():
            m = evaluate(tw.y.values, sp.predict_proba(tw[FEATURES])[:, 1], cfg)
            spatial = {"held_out_region": "Western Province", "roc_auc": m["roc_auc"], "pr_auc": m["pr_auc"],
                       "recall_high": m["at_threshold"]["High+"]["recall"], "positives": m["positives"]}

    if best == "xgboost":
        booster = est.get_booster()
        contrib = booster.predict(xgb.DMatrix(te[FEATURES], missing=np.nan), pred_contribs=True)[:, :-1]
        importance = dict(zip(FEATURES, np.abs(contrib).mean(axis=0).round(4).tolist()))
    else:
        importance = dict(zip(FEATURES, np.abs(est.named_steps["logisticregression"].coef_[0]).round(4).tolist()))

    settings = get_settings()
    existing = db.scalar(text("SELECT count(*) FROM model_versions")) or 0
    version = version or f"0.{existing + 1}.0"
    settings.model_store.mkdir(parents=True, exist_ok=True)
    path = settings.model_store / f"impact_risk_{version}.joblib"
    joblib.dump({"estimator": est, "algorithm": best, "features": FEATURES, "train_median": tr[FEATURES].median().to_dict()}, path)

    obs_kind = cube.observed_kind
    simulated = "simulated" in obs_kind or "simulated" in cube.forecast_kind
    rec = ModelVersion(
        model_name="Rainfall-impact risk (72 h, sector)",
        version=version,
        algorithm=best,
        target_definition=TARGET_DEFINITION,
        features=FEATURES,
        training_dataset={
            "observed_rainfall_kind": obs_kind,
            "forecast_kind": cube.forecast_kind,
            "impact_labels": "simulated impact reports" if simulated else "impact_reports table",
            "unit": "sector x issue date (every 2nd day)",
            "train_period": [str(tr.issue_date.min().date()), str(tr.issue_date.max().date())],
            "validation_period": [str(va.issue_date.min().date()), str(va.issue_date.max().date())],
            "test_period": [str(te.issue_date.min().date()), str(te.issue_date.max().date())],
            "train_rows": int(len(tr)), "validation_rows": int(len(va)), "test_rows": int(len(te)),
            "train_positives": int(tr.y.sum()), "validation_positives": int(va.y.sum()), "test_positives": int(te.y.sum()),
            "climatology_base_period_end": str(train_end),
            "split": "chronological (train / validation / test); spatial hold-out reported separately",
            "unavailable_inputs": UNAVAILABLE_FEATURES,
        },
        evaluation_metrics={
            "selected_by": "validation PR-AUC among candidates consistent with expected physical directions",
            "validation": selection,
            "test": test_metrics,
            "selected": best,
            "by_province_test": by_province,
            "by_forecast_rainfall_test": by_rain,
            "spatial_holdout": spatial,
            "feature_importance": importance,
            "thresholds": {c["name"]: c["min_probability"] for c in cfg["risk_categories"]},
            "thresholds_status": cfg.get("approval_status"),
        },
        deployment_status="candidate",
        artifact_path=path.name,  # relative to settings.model_store, so the store can move
        artifact_blob=path.read_bytes(),
        trained_on_simulated_data=simulated,
        known_limitations=[
            *(["Trained and evaluated on SIMULATED rainfall and impact records: metrics show that the "
               "pipeline works, not that the model is skilful on real events."] if simulated else []),
            "Impact labels depend on reporting: unreported events look like true negatives.",
            "Land cover and drainage are not yet used (datasets not integrated).",
            "Sector-level averages hide very local hazards (e.g. a single steep slope or a blocked culvert).",
            "Copernicus GLO-90 is a surface model (includes trees and buildings); slopes are approximate.",
            "OpenStreetMap facility and road coverage is incomplete in places.",
            "Risk category cut-offs are placeholders pending approval by Meteo Rwanda / MINEMA.",
        ],
        created_at=datetime.now(timezone.utc),
    )
    db.add(rec)
    db.flush()
    if activate:
        db.execute(text("UPDATE model_versions SET deployment_status='archived' WHERE deployment_status='active'"))
        rec.deployment_status = "active"
    db.commit()
    _cache.clear()
    return rec


def summarize(rec: ModelVersion) -> str:
    m = rec.evaluation_metrics["test"][rec.algorithm]
    return json.dumps({k: m[k] for k in ("roc_auc", "pr_auc", "brier", "positives", "base_rate")}, indent=1)
