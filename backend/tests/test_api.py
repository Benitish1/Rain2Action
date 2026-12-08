"""Integration tests against the seeded demo database (python scripts/seed.py).

Skipped automatically when the database is not reachable or not seeded.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db import engine
from app.main import app

PW = "Rain2Action!demo"


def _seeded() -> bool:
    try:
        with engine.connect() as c:
            return bool(c.execute(text("SELECT count(*) FROM assessment_runs WHERE mode='operational'")).scalar())
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _seeded(), reason="demo database not available")
client = TestClient(app)


@pytest.fixture(scope="module", autouse=True)
def _cleanup():
    """Leave the demo database as we found it (audit-log entries are kept on purpose)."""
    with engine.connect() as c:
        start_import = c.execute(text("SELECT coalesce(max(import_id), 0) FROM data_imports")).scalar()
        start_ds = c.execute(text("SELECT coalesce(max(dataset_id), 0) FROM datasets")).scalar()
    yield
    with engine.begin() as c:
        c.execute(text("DELETE FROM impact_reports WHERE import_id > :i"), {"i": start_import})
        c.execute(text("DELETE FROM data_imports WHERE import_id > :i"), {"i": start_import})
        c.execute(text("DELETE FROM datasets WHERE dataset_id > :d"), {"d": start_ds})


def token(email: str) -> dict:
    r = client.post("/api/auth/login", json={"email": email, "password": PW})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="module")
def admin():
    return token("admin@rain2action.demo")


def test_login_rejects_bad_password():
    assert client.post("/api/auth/login", json={"email": "admin@rain2action.demo", "password": "nope"}).status_code == 401


def test_requires_authentication():
    assert client.get("/api/dashboard/summary").status_code == 401


def test_dashboard_reports_data_and_warnings(admin):
    s = client.get("/api/dashboard/summary", headers=admin).json()
    assert s["latest_run"]["n_areas"] == 416
    assert s["demo_mode"] is True
    assert any("Demonstration" in w["title"] for w in s["warnings"])
    assert any("could not be assessed" in w["title"] for w in s["warnings"])  # Nyamasheke outage surfaced


def test_every_sector_assessed_and_missing_data_never_low(admin):
    rows = client.get("/api/assessments/map", params={"level": "sector"}, headers=admin).json()["areas"]
    assert len(rows) == 416
    for r in rows:
        if r["data_quality_status"] == "insufficient":
            assert r["risk_category"] == "Insufficient Data" and r["risk_score"] is None
        else:
            assert r["risk_score"] is not None


def test_assessment_detail_is_explained(admin):
    items = client.get("/api/assessments", params={"category": ["High", "Very High"], "limit": 1}, headers=admin).json()["items"]
    a = client.get(f"/api/assessments/{items[0]['assessment_id']}", headers=admin).json()
    assert a["contributing_factors"] and a["confidence"]["limitations"]
    assert "not confirmed damage" in a["impact_summary"]["disclaimer"]
    assert a["recommendations"] and all(r["rationale"] for r in a["recommendations"])
    for f in a["contributing_factors"]:  # physically consistent explanations
        if f["feature"] in ("forecast_72h_mm", "observed_7d_mm") and f["value"] and f["value"] > 60:
            assert f["contribution"] > 0


def test_viewer_cannot_see_details_or_admin_pages():
    v = token("viewer@rain2action.demo")
    aid = client.get("/api/assessments", params={"limit": 1}, headers=v).json()["items"][0]["assessment_id"]
    assert client.get(f"/api/assessments/{aid}", headers=v).json().get("restricted") is True
    assert client.get("/api/users", headers=v).status_code == 403
    assert client.get("/api/recommendations", headers=v).status_code == 403
    assert client.post("/api/assessments/runs", json={"issue_date": "2026-12-08"}, headers=v).status_code == 403


def test_district_authority_is_scoped():
    h = token("rubavu@rain2action.demo")
    recs = client.get("/api/recommendations", headers=h).json()["items"]
    assert all(r["district"] == "Rubavu" for r in recs)
    other = client.get("/api/assessments", params={"limit": 500}, headers=h).json()["items"]
    outside = next(r for r in other if r["district"] != "Rubavu")
    assert client.get(f"/api/assessments/{outside['assessment_id']}", headers=h).status_code == 403


def test_recommendation_review_requires_reason_to_reject_and_is_audited(admin):
    officer = token("officer@rain2action.demo")
    rec = client.get("/api/recommendations", params={"status": "pending"}, headers=officer).json()["items"][0]
    rid = rec["recommendation_id"]
    assert client.patch(f"/api/recommendations/{rid}", json={"review_status": "rejected"}, headers=officer).status_code == 422
    r = client.patch(f"/api/recommendations/{rid}", json={"review_status": "approved", "review_note": "test"}, headers=officer)
    assert r.status_code == 200 and r.json()["review_status"] == "approved"
    logs = client.get("/api/audit-logs", headers=admin).json()
    assert any(l["action"] == "recommendation_reviewed" and l["entity_id"] == str(rid) for l in logs)
    with engine.begin() as c:
        c.execute(text("UPDATE recommendations SET review_status='pending', reviewed_by=NULL, reviewed_at=NULL, "
                       "review_note=NULL WHERE recommendation_id = :r"), {"r": rid})


def test_only_meteorologist_can_approve_thresholds(admin):
    t = client.get("/api/rainfall/thresholds", headers=admin).json()[0]
    assert client.patch(f"/api/rainfall/thresholds/{t['threshold_id']}", json={"approval_status": "approved"}, headers=admin).status_code == 403


def test_import_validation_report(admin):
    ds = client.post("/api/data/datasets", headers=admin, json={
        "name": f"pytest sample {id(admin)}", "category": "impacts", "data_kind": "simulated", "source": "pytest"}).json()
    csv = b"event_time,impact_category,latitude,longitude\n2026-12-05T10:00:00Z,flooding,-1.95,30.06\n2026-12-05T10:00:00Z,flooding,30.06,-1.95\nbad,meteor,-1.9,30.0\n"
    r = client.post("/api/data/import", headers=admin, files={"file": ("impacts.csv", csv, "text/csv")},
                    data={"import_type": "impact_reports", "dataset_id": str(ds["dataset_id"])}).json()
    assert r["status"] == "partial"
    assert r["rows_accepted"] == 1 and r["rows_rejected"] == 2
    assert any("swapped" in i["message"] for i in r["issues"])


def test_failed_import_is_recorded(admin):
    ds = client.get("/api/data/datasets", headers=admin).json()[0]
    r = client.post("/api/data/import", headers=admin, files={"file": ("x.csv", b"a,b\n1,2\n", "text/csv")},
                    data={"import_type": "area_rainfall", "dataset_id": str(ds["dataset_id"])}).json()
    assert r["status"] == "failed" and "Missing required column" in r["error_message"]
    assert client.get("/api/data/imports", headers=admin).json()[0]["status"] == "failed"
