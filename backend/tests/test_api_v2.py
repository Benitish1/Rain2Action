"""Integration tests for the newer modules, against a seeded demo database. They remove what they create."""

import io
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text

from app import security
from app.config import get_settings
from app.db import engine
from app.main import app

from .test_api import _seeded, token

pytestmark = pytest.mark.skipif(not _seeded(), reason="demo database not available")
client = TestClient(app)
TABLES = [("notification_deliveries", "delivery_id"), ("community_reports", "report_id"), ("impact_reports", "report_id"),
          ("notifications", "notification_id"), ("scenarios", "scenario_id")]


@pytest.fixture(scope="module", autouse=True)
def _cleanup():
    with engine.connect() as c:
        start = {t: c.execute(text(f"SELECT coalesce(max({k}), 0) FROM {t}")).scalar() for t, k in TABLES}
        prefs = {(r.user_id, r.channel) for r in c.execute(text("SELECT user_id, channel FROM notification_preferences"))}
        had_ds = c.execute(text("SELECT count(*) FROM datasets WHERE name LIKE 'Community impact%'")).scalar()
    yield
    with engine.begin() as c:
        for t, k in TABLES:
            c.execute(text(f"DELETE FROM {t} WHERE {k} > :v"), {"v": start[t]})
        for r in c.execute(text("SELECT user_id, channel FROM notification_preferences")).all():
            if (r.user_id, r.channel) not in prefs:
                c.execute(text("DELETE FROM notification_preferences WHERE user_id=:u AND channel=:c"), {"u": r.user_id, "c": r.channel})
        if not had_ds:
            c.execute(text("DELETE FROM datasets WHERE name LIKE 'Community impact%'"))


@pytest.fixture(autouse=True)
def _fresh_limits():
    security._hits.clear()


@pytest.fixture(scope="module")
def users():
    return {k: token(f"{k}@rain2action.demo") for k in ("admin", "officer", "rubavu", "analyst", "viewer", "meteorologist")}


def _photo() -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (40, 30), "blue").save(b, "PNG")
    return b.getvalue()


def _form(**kw) -> dict:
    return {"event_time": (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat(), "impact_category": "flooding",
            "severity": "high", "description": "Water entered houses near the market.", **kw}


def _sector(district: str) -> int:
    areas = client.get("/api/public/areas").json()
    return next(d for d in areas if d["district"] == district)["sectors"][0]["area_id"]


# ------------------------------------------------------------------ community reports


def test_report_life_cycle(users):
    r = client.post("/api/public/reports", data=_form(area_id=_sector("Rubavu"), reporter_contact="+250780000000"),
                    files=[("files", ("a.png", _photo(), "image/png"))])
    assert r.status_code == 201, r.text
    ref = r.json()["reference"]
    public = client.get(f"/api/public/reports/{ref}").json()
    assert public["status"] == "Received" and "description" not in public

    officer = users["officer"]
    item = next(i for i in client.get("/api/reports", headers=officer).json()["items"] if i["reference"] == ref)
    rid = item["report_id"]
    assert item["reporter_contact"] == "+250780000000"
    met = next(i for i in client.get("/api/reports", headers=users["meteorologist"]).json()["items"] if i["reference"] == ref)
    assert "reporter_contact" not in met  # personal data is for reviewers only
    detail = client.get(f"/api/reports/{rid}", headers=officer).json()
    photo = client.get(f"/api/reports/{rid}/evidence/{detail['evidence'][0]['evidence_id']}", headers=officer)
    assert photo.headers["content-type"] == "image/jpeg" and photo.content[:2] == b"\xff\xd8"
    assert client.get(f"/api/reports/{rid}/evidence/{detail['evidence'][0]['evidence_id']}").status_code == 401

    assert client.patch(f"/api/reports/{rid}", json={"status": "rejected"}, headers=officer).status_code == 422  # needs a reason
    v = client.patch(f"/api/reports/{rid}", json={"status": "verified"}, headers=officer).json()
    with engine.connect() as c:
        rec = c.execute(text("SELECT data_kind FROM impact_reports WHERE report_id=:i"), {"i": v["impact_report_id"]}).scalar()
    assert rec == "simulated"  # demo entries never count as real events
    assert client.patch(f"/api/reports/{rid}", json={"status": "verified"}, headers=officer).status_code == 409
    back = client.patch(f"/api/reports/{rid}", json={"status": "under_review", "note": "wrong sector"}, headers=officer).json()
    assert back["impact_report_id"] is None
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM impact_reports WHERE report_id=:i"), {"i": v["impact_report_id"]}).scalar() == 0


def test_district_reviewers_only_see_their_district(users):
    r = client.post("/api/reports", data=_form(area_id=_sector("Huye")), headers=users["viewer"])
    assert r.status_code == 201, r.text
    rid, h = r.json()["report_id"], users["rubavu"]
    assert all(i["district"] == "Rubavu" for i in client.get("/api/reports", headers=h).json()["items"])
    assert client.get(f"/api/reports/{rid}", headers=h).status_code == 403
    assert client.patch(f"/api/reports/{rid}", json={"status": "verified"}, headers=h).status_code == 403
    assert client.get("/api/reports", headers=users["viewer"]).status_code == 403


def test_nobody_verifies_their_own_report(users):
    rid = client.post("/api/reports", data=_form(area_id=_sector("Huye")), headers=users["officer"]).json()["report_id"]
    assert client.patch(f"/api/reports/{rid}", json={"status": "verified"}, headers=users["officer"]).status_code == 403


@pytest.mark.parametrize("change", [
    {"impact_category": "meteor"}, {"description": "short"}, {"area_id": 1}, {"latitude": 48.8, "longitude": 2.3},
    {"latitude": -1.9}, {"event_time": "2031-01-01T00:00:00Z"}, {"event_time": "2020-01-01T00:00:00Z"}, {"website": "spam"}])
def test_bad_reports_are_refused(change):
    assert client.post("/api/public/reports", data={**_form(area_id=_sector("Huye")), **change}).status_code == 422


def test_public_submission_is_rate_limited():
    codes = [client.post("/api/public/reports", data=_form(area_id=_sector("Huye"))).status_code for _ in range(6)]
    assert codes == [201] * 5 + [429]


# ------------------------------------------------------------------ notifications


def test_channel_preferences_and_dry_run_delivery(users):
    h = users["officer"]
    assert client.put("/api/notifications/preferences/sms", json={"destination": "12"}, headers=h).status_code == 422
    r = client.put("/api/notifications/preferences/sms", json={"destination": "0780 000 000", "min_priority": "high"}, headers=h)
    assert r.json()["destination"] == "+250780000000"
    client.post("/api/public/reports", data=_form(area_id=_sector("Huye"), severity="high"))
    client.post("/api/public/reports", data=_form(area_id=_sector("Huye"), severity="low"))  # below the chosen priority
    items = client.get("/api/notifications/deliveries", headers=h).json()["items"]
    assert len(items) == 1 and items[0]["status"] == "dry_run" and "0000" not in items[0]["destination"][4:-3]
    assert client.get("/api/notifications/deliveries", params={"all_users": True}, headers=h).status_code == 403
    assert client.get("/api/notifications/deliveries", params={"all_users": True}, headers=users["admin"]).status_code == 200


def test_delivery_report_webhook(users, monkeypatch):
    with engine.begin() as c:
        c.execute(text("UPDATE notification_deliveries SET status='sent', provider_message_id='M1' WHERE delivery_id = "
                       "(SELECT max(delivery_id) FROM notification_deliveries)"))
    assert client.post("/api/webhooks/sms/guess", data={"id": "M1", "status": "Success"}).status_code == 404
    monkeypatch.setattr(get_settings(), "webhook_token", "secret-token")
    assert client.post("/api/webhooks/sms/guess", data={"id": "M1", "status": "Success"}).status_code == 404
    assert client.post("/api/webhooks/sms/secret-token", data={"id": "M1", "status": "Success"}).json() == {"updated": True}
    assert client.post("/api/webhooks/sms/secret-token", data={"id": "M1", "status": "Failed"}).json() == {"updated": False}


# ------------------------------------------------------------------ scenarios


def test_unchanged_scenario_changes_nothing_and_more_rain_never_lowers_risk(users):
    h = users["analyst"]
    same = client.post("/api/scenarios/simulate", json={}, headers=h).json()
    assert len(same["areas"]) == 416 and all(a["delta"] in (0, None) for a in same["areas"])
    wet = client.post("/api/scenarios/simulate", json={"forecast_multiplier": 1.5, "forecast_add_mm": 40, "antecedent_multiplier": 1.5},
                      headers=h).json()
    assert all(a["delta"] is None or a["delta"] >= -1e-3 for a in wet["areas"])
    assert wet["summary"]["scenario"]["sectors_high"] > wet["summary"]["baseline"]["sectors_high"]
    for a in wet["areas"]:  # missing data stays missing
        assert (a["risk_category"] == "Insufficient Data") == (a["baseline_category"] == "Insufficient Data")


def test_simulator_reproduces_the_stored_assessment(users):
    """A negligible change must give the stored likelihood, or the simulator and the assessment engine disagree."""
    r = client.post("/api/scenarios/simulate", json={"forecast_multiplier": 1.0000001}, headers=users["analyst"]).json()
    d = [abs(a["delta"]) for a in r["areas"] if a["delta"] is not None]
    assert len(d) > 300 and max(d) < 0.005


def test_scenario_scope_saving_and_permissions(users):
    h = users["officer"]
    district = next(a for a in client.get("/api/areas", params={"level": "district"}, headers=h).json() if a["area_name"] == "Musanze")
    body = {"area_id": district["area_id"], "forecast_multiplier": 2}
    r = client.post("/api/scenarios/simulate", json=body, headers=h).json()
    assert {a["district"] for a in r["areas"] if a["in_scope"]} == {"Musanze"}
    s = client.post("/api/scenarios", json={**body, "name": "Musanze double"}, headers=h).json()
    assert client.delete(f"/api/scenarios/{s['scenario_id']}", headers=users["analyst"]).status_code == 403
    assert client.delete(f"/api/scenarios/{s['scenario_id']}", headers=h).status_code == 204
    assert client.post("/api/scenarios/simulate", json={}, headers=users["viewer"]).status_code == 403
    assert client.post("/api/scenarios/simulate", json={"forecast_multiplier": 50}, headers=h).status_code == 422


def test_sensitivity_is_monotone_and_marks_category_changes(users):
    a = client.get("/api/assessments", params={"category": "Moderate", "limit": 1}, headers=users["admin"]).json()["items"][0]
    s = client.get(f"/api/assessments/{a['assessment_id']}/sensitivity", headers=users["admin"]).json()
    p = [x["risk_score"] for x in s["points"]]
    assert all(b >= a - 1e-3 for a, b in zip(p, p[1:]))
    assert [c["category"] for c in s["category_starts"]] == ["Moderate", "High", "Very High"]


# ------------------------------------------------------------------ exposure, climate data, monitoring


def test_exposure_and_vulnerability(users):
    h = users["admin"]
    v = client.get("/api/geo/vulnerability", headers=h).json()
    assert len(v["areas"]) == 416 and v["approval_status"] == "placeholder"
    e = client.get("/api/geo/exposure", headers=h).json()
    assert e["totals"]["sectors"] > 0 and e["assets"] and "not confirmed damage" in e["note"]
    scoped = client.get("/api/geo/exposure", headers=users["rubavu"]).json()
    assert {a["district"] for a in scoped["assets"]} <= {"Rubavu"}
    other = _sector("Huye")
    assert client.get("/api/geo/infrastructure", params={"area_id": other}, headers=users["rubavu"]).status_code == 403
    assert client.get("/api/geo/infrastructure", params={"area_id": other}, headers=h).json()["type"] == "FeatureCollection"


def test_climate_sources_and_permissions(users):
    s = client.get("/api/climate/sources", headers=users["analyst"]).json()
    assert {x["source_key"] for x in s["sources"]} == {"chirps_v3", "meteo_rwanda"}
    assert client.post("/api/climate/sync", json={}, headers=users["analyst"]).status_code == 403
    assert client.post("/api/climate/sync", json={"source_key": "meteo_rwanda"}, headers=users["admin"]).status_code == 409
    assert client.post("/api/climate/sync", json={"start": "2026-02-01", "end": "2026-01-01"}, headers=users["admin"]).status_code == 422


def test_real_station_import_stays_out_of_the_simulated_series(users):
    h = users["admin"]
    ds = client.post("/api/data/datasets", headers=h, json={"name": "pytest gauges", "category": "rainfall", "data_kind": "observed",
                                                           "source": "pytest"}).json()
    try:
        csv = b"station_id,latitude,longitude,observation_time,rainfall_mm\nPYT1,-1.95,30.06,2026-12-05T06:00:00Z,33.3\n"
        r = client.post("/api/data/import", headers=h, files={"file": ("s.csv", csv, "text/csv")},
                        data={"import_type": "station_observations", "dataset_id": str(ds["dataset_id"])}).json()
        assert r["status"] == "success", r
        with engine.connect() as c:
            p = {"d": ds["dataset_id"]}
            assert c.execute(text("SELECT count(*) FROM area_rainfall_daily WHERE dataset_id=:d"), p).scalar() == 0
            assert c.execute(text("SELECT rainfall_mm FROM rainfall_products WHERE dataset_id=:d"), p).scalar() == 33.3
    finally:
        with engine.begin() as c:
            for t in ("rainfall_products", "weather_observations", "weather_stations", "data_imports", "datasets"):
                c.execute(text(f"DELETE FROM {t} WHERE dataset_id=:d"), {"d": ds["dataset_id"]})


def test_model_monitoring_does_not_claim_real_skill(users):
    mid = client.get("/api/models", headers=users["analyst"]).json()["items"][0]["model_id"]
    m = client.get(f"/api/models/{mid}/monitoring", headers=users["analyst"]).json()
    assert m["real_world"]["status"] == "insufficient_evidence" and m["real_world"]["metrics"] is None


def test_activating_the_active_model_keeps_it_active(users):
    active = next(m for m in client.get("/api/models", headers=users["admin"]).json()["items"] if m["deployment_status"] == "active")
    r = client.post(f"/api/models/{active['model_id']}/activate", json={}, headers=users["admin"])
    assert r.json()["deployment_status"] == "active"
    items = client.get("/api/models", headers=users["admin"]).json()["items"]
    assert [m["model_id"] for m in items if m["deployment_status"] == "active"] == [active["model_id"]]


# ------------------------------------------------------------------ security


def test_repeated_failed_sign_ins_are_blocked_per_account():
    email = "nobody-pytest@rain2action.demo"
    try:
        n = get_settings().login_max_failures
        codes = [client.post("/api/auth/login", json={"email": email, "password": "x"}).status_code for _ in range(n + 1)]
        assert codes == [401] * n + [429]
        assert token("viewer@rain2action.demo")  # other accounts are not affected
    finally:
        with engine.begin() as c:
            c.execute(text("DELETE FROM audit_logs WHERE details->>'email' = :e"), {"e": email})


def test_password_change_signs_out_existing_sessions(users):
    h = users["admin"]
    email = "pytest-user@example.com"
    u = client.post("/api/users", headers=h, json={"full_name": "Py Test", "email": email, "password": "first password", "role": "viewer"}).json()
    try:
        t = client.post("/api/auth/login", json={"email": email, "password": "first password"}).json()["access_token"]
        old = {"Authorization": f"Bearer {t}"}
        assert client.get("/api/auth/me", headers=old).status_code == 200
        with engine.begin() as c:  # as if the change happened after the token's one-second timestamp
            client.patch(f"/api/users/{u['user_id']}", headers=h, json={"password": "second password"})
            c.execute(text("UPDATE users SET password_changed_at = now() + interval '2 seconds' WHERE user_id=:u"), {"u": u["user_id"]})
        assert client.get("/api/auth/me", headers=old).status_code == 401
    finally:
        with engine.begin() as c:
            c.execute(text("DELETE FROM audit_logs WHERE user_id=:u"), {"u": u["user_id"]})
            c.execute(text("DELETE FROM users WHERE user_id=:u"), {"u": u["user_id"]})


def test_security_headers_and_every_private_route_needs_sign_in():
    r = client.get("/api/health")
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
    open_paths = ("/api/health", "/api/auth/login", "/api/public/", "/api/webhooks/")
    for path, ops in app.openapi()["paths"].items():
        if path.startswith(open_paths):
            continue
        for method in ops:
            url = path.replace("{", "").replace("}", "")
            for name in ("area_id", "user_id", "model_id", "import_id", "report_id", "evidence_id", "assessment_id", "notification_id",
                         "recommendation_id", "threshold_id", "scenario_id", "delivery_id"):
                url = url.replace(name, "1")
            assert client.request(method.upper(), url).status_code == 401, f"{method} {path} is open"
