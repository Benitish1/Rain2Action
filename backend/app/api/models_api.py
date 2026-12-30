import threading

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..db import SessionLocal, get_db
from ..models import ModelVersion, User
from ..security import audit, require
from ..services import monitoring, risk_model

router = APIRouter(prefix="/models", tags=["model performance"])

_training = {"running": False, "error": None}


def m_out(m: ModelVersion, full: bool = False) -> dict:
    sel = (m.evaluation_metrics or {}).get("test", {}).get(m.algorithm, {})
    out = {
        "model_id": m.model_id, "model_name": m.model_name, "version": m.version, "algorithm": m.algorithm,
        "deployment_status": m.deployment_status, "created_at": m.created_at,
        "trained_on_simulated_data": m.trained_on_simulated_data,
        "headline": {k: sel.get(k) for k in ("roc_auc", "pr_auc", "brier", "base_rate", "positives", "n")},
        "recall_high": sel.get("at_threshold", {}).get("High+", {}).get("recall"),
        "precision_high": sel.get("at_threshold", {}).get("High+", {}).get("precision"),
    }
    if full:
        out.update({"target_definition": m.target_definition, "features": m.features, "training_dataset": m.training_dataset,
                    "evaluation_metrics": m.evaluation_metrics, "known_limitations": m.known_limitations,
                    "artifact": m.artifact_path.replace("\\", "/").split("/")[-1]})
    return out


@router.get("")
def list_models(db: Session = Depends(get_db), _: User = Depends(require("view_models"))):
    return {"training": _training, "items": [m_out(m) for m in db.scalars(select(ModelVersion).order_by(ModelVersion.created_at.desc()))]}


@router.get("/{model_id}")
def model_detail(model_id: int, db: Session = Depends(get_db), _: User = Depends(require("view_models"))):
    m = db.get(ModelVersion, model_id)
    if m is None:
        raise HTTPException(404, "Model not found")
    return m_out(m, full=True)


def _train_job(user_id: int):
    db = SessionLocal()
    try:
        rec = risk_model.train_and_register(db, activate=False)
        audit(db, db.get(User, user_id), "model_trained", "model_version", rec.model_id, {"version": rec.version})
        db.commit()
        _training["error"] = None
    except Exception as e:
        _training["error"] = str(e)[:500]
    finally:
        _training["running"] = False
        db.close()


@router.get("/{model_id}/monitoring")
def model_monitoring(model_id: int, days: int = Query(60, ge=14, le=365), db: Session = Depends(get_db),
                     _: User = Depends(require("view_models"))):
    """Input drift, live performance and the state of real-world evidence for one version."""
    m = db.get(ModelVersion, model_id)
    if m is None:
        raise HTTPException(404, "Model not found")
    high = risk_model.risk_config()["risk_categories"][2]["min_probability"]
    return {"drift": monitoring.input_drift(db, m), "performance": monitoring.live_performance(db, m, days, high),
            "real_world": monitoring.real_world_validation(db, m)}


@router.post("/train", status_code=202)
def train(user: User = Depends(require("train_models"))):
    """Retrain on the current database as a *candidate* version. Activation is a separate, deliberate step."""
    if _training["running"]:
        raise HTTPException(409, "A training job is already running")
    _training.update(running=True, error=None)
    threading.Thread(target=_train_job, args=(user.user_id,), daemon=True).start()
    return {"status": "started"}


@router.post("/{model_id}/activate")
def activate(model_id: int, db: Session = Depends(get_db), user: User = Depends(require("train_models"))):
    m = db.get(ModelVersion, model_id)
    if m is None:
        raise HTTPException(404, "Model not found")
    db.execute(text("UPDATE model_versions SET deployment_status='archived' WHERE deployment_status='active' AND model_id <> :m"),
               {"m": model_id})
    m.deployment_status = "active"
    audit(db, user, "model_activated", "model_version", m.model_id, {"version": m.version})
    db.commit()
    risk_model._cache.clear()
    return m_out(m)
