from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Scenario, User
from ..security import audit, require
from ..services import scenarios as sc
from .common import area_or_404, get_run, run_out, sector_ids_for

router = APIRouter(prefix="/scenarios", tags=["scenario simulator"])
NOTE = "Hypothetical scenario: not a forecast, not an assessment and not a warning."


class ScenarioIn(BaseModel):
    run_id: int | None = None
    area_id: int | None = None  # province, district or sector; empty = the whole country
    forecast_multiplier: float = Field(1.0, ge=0, le=5)
    forecast_add_mm: float = Field(0.0, ge=0, le=300)
    antecedent_multiplier: float = Field(1.0, ge=0, le=5)


class ScenarioSave(ScenarioIn):
    name: str = Field(min_length=3, max_length=120)


def _simulate(db: Session, body: ScenarioIn) -> dict:
    run = get_run(db, body.run_id)
    if run.model is None:
        raise HTTPException(409, "This run has no model version to simulate with")
    area = area_or_404(db, body.area_id) if body.area_id else None
    params = {**body.model_dump(exclude={"name"}), "run_id": run.run_id, "area_name": area.area_name if area else "Rwanda"}
    out = sc.simulate(db, run, params, set(sector_ids_for(db, body.area_id)) if area else None)
    return {**out, "run": run_out(run), "note": NOTE, "data_kind": "simulated"}


@router.get("/presets")
def presets(_: User = Depends(require("run_scenarios"))):
    return sc.PRESETS


@router.post("/simulate")
def simulate(body: ScenarioIn, db: Session = Depends(get_db), _: User = Depends(require("run_scenarios"))):
    return _simulate(db, body)


def _out(s: Scenario) -> dict:
    return {"scenario_id": s.scenario_id, "name": s.name, "parameters": s.parameters, "summary": s.summary, "run_id": s.run_id,
            "created_by": s.author.full_name, "created_by_id": s.created_by, "created_at": s.created_at}


@router.get("")
def saved(db: Session = Depends(get_db), _: User = Depends(require("run_scenarios"))):
    return [_out(s) for s in db.scalars(select(Scenario).order_by(Scenario.created_at.desc()).limit(50))]


@router.post("", status_code=201)
def save(body: ScenarioSave, db: Session = Depends(get_db), user: User = Depends(require("run_scenarios"))):
    res = _simulate(db, body)
    s = Scenario(name=body.name.strip(), parameters=res["parameters"], summary=res["summary"], run_id=res["run"]["run_id"],
                 created_by=user.user_id)
    db.add(s)
    db.flush()
    audit(db, user, "scenario_saved", "scenario", s.scenario_id, {"name": s.name, **s.parameters})
    db.commit()
    return _out(s)


@router.delete("/{scenario_id}", status_code=204)
def delete(scenario_id: int, db: Session = Depends(get_db), user: User = Depends(require("run_scenarios"))):
    s = db.get(Scenario, scenario_id)
    if s is None:
        raise HTTPException(404, "Scenario not found")
    if s.created_by != user.user_id and user.role != "admin":
        raise HTTPException(403, "Only the author or an administrator can delete a scenario")
    audit(db, user, "scenario_deleted", "scenario", s.scenario_id, {"name": s.name})
    db.delete(s)
    db.commit()
