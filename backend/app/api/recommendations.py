from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from ..db import get_db
from ..models import GeographicArea, Recommendation, RiskAssessment, User
from ..security import audit, require
from .assessments import _rec_out
from .common import check_area_scope, get_run

router = APIRouter(prefix="/recommendations", tags=["recommendations"])


def _full(r: Recommendation) -> dict:
    a = r.assessment
    s = a.area
    return {**_rec_out(r), "assessment_id": a.assessment_id, "area_id": s.area_id, "area_name": s.area_name,
            "district": s.parent.area_name if s.parent else None,
            "district_id": s.parent_area_id, "risk_category": a.risk_category, "risk_score": a.risk_score,
            "valid_from": a.valid_from, "valid_to": a.valid_to}


@router.get("")
def list_recommendations(status: str | None = None, run_id: int | None = None, district_id: int | None = None,
                         category: str | None = None, db: Session = Depends(get_db),
                         user: User = Depends(require("view_recommendations"))):
    run = get_run(db, run_id)
    q = (select(Recommendation).join(RiskAssessment).join(GeographicArea, GeographicArea.area_id == RiskAssessment.area_id)
         .where(RiskAssessment.run_id == run.run_id)
         .options(joinedload(Recommendation.assessment).joinedload(RiskAssessment.area).joinedload(GeographicArea.parent),
                  joinedload(Recommendation.reviewer)))
    if status:
        q = q.where(Recommendation.review_status == status)
    if user.role == "district_authority":
        district_id = user.area_id
    if district_id:
        q = q.where(GeographicArea.parent_area_id == district_id)
    if category:
        q = q.where(Recommendation.recommendation_category == category)
    items = [_full(r) for r in db.scalars(q).unique()]
    items.sort(key=lambda r: (-(r["risk_score"] or 0), r["priority"]))
    counts = {}
    for r in items:
        counts[r["review_status"]] = counts.get(r["review_status"], 0) + 1
    return {"run_id": run.run_id, "total": len(items), "counts": counts, "items": items}


class ReviewIn(BaseModel):
    review_status: str | None = Field(default=None, pattern="^(pending|approved|rejected)$")
    recommendation_text: str | None = Field(default=None, min_length=10, max_length=2000)
    review_note: str | None = Field(default=None, max_length=2000)


@router.patch("/{recommendation_id}")
def review(recommendation_id: int, body: ReviewIn, db: Session = Depends(get_db),
           user: User = Depends(require("review_recommendations"))):
    """Human review (FR-030): edit the wording, approve or reject. Every change is logged."""
    r = db.get(Recommendation, recommendation_id)
    if r is None:
        raise HTTPException(404, "Recommendation not found")
    check_area_scope(db, user, r.assessment.area_id)
    if body.review_status == "rejected" and not (body.review_note or r.review_note):
        raise HTTPException(422, "Please give a reason when rejecting a recommendation")
    before = {"text": r.recommendation_text, "status": r.review_status}
    if body.recommendation_text is not None:
        r.recommendation_text = body.recommendation_text.strip()
    if body.review_note is not None:
        r.review_note = body.review_note
    if body.review_status is not None:
        r.review_status = body.review_status
    r.reviewed_by, r.reviewed_at = user.user_id, datetime.now(timezone.utc)
    audit(db, user, "recommendation_reviewed", "recommendation", r.recommendation_id,
          {"before": before, "after": {"text": r.recommendation_text, "status": r.review_status}, "note": r.review_note})
    db.commit()
    db.refresh(r)
    return _full(r)
