"""Unit tests for phases 1 to 7 that need no database or network."""

import io
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException

from app.config import Settings
from app.models import Notification, NotificationDelivery
from app.services import climate, delivery, ingestion, monitoring, scenarios
from app.services.features import antecedent_index
from app.services.infrastructure import vulnerability, vulnerability_config

# ------------------------------------------------------------------ real climate data


def test_station_totals_are_averaged_across_stations_not_summed():
    t = pd.to_datetime(["2026-12-01T06:00Z", "2026-12-01T12:00Z", "2026-12-01T06:00Z"])
    out = pd.DataFrame({"sector_id": [1, 1, 1], "station_id": ["A", "A", "B"], "time": t, "rainfall_mm": [10.0, 20.0, 50.0]})
    assert ingestion.station_daily_means(out).rainfall_mm.tolist() == [40.0]  # mean of 30 and 50


def test_sector_means_weight_cells_and_need_half_coverage():
    W = np.array([[1.0, 3.0], [1.0, 3.0]])
    assert climate.sector_means(W, np.array([[4.0, 8.0]])).tolist() == [7.0, 7.0]
    assert climate.sector_means(W, np.array([[np.nan, 8.0]]))[0] == 8.0
    assert np.isnan(climate.sector_means(W, np.array([[4.0, np.nan]]))[0])  # only a quarter covered


def test_validate_day_rejects_implausible_values():
    df, issues = climate.validate_day(np.array([1, 2, 3, 4]), np.array([5.0, 900.0, np.nan, 200.0]), date(2026, 1, 1), "final")
    assert df.area_id.tolist() == [1, 4]
    assert df.quality_status.tolist() == ["valid", "suspect"]
    assert {i["issue"] for i in issues} == {"missing_value", "anomalous_value"}


@pytest.mark.parametrize("latest,failures,expected", [
    (None, 0, "no_data"), (date(2026, 12, 25), 0, "fresh"), (date(2026, 12, 25), 3, "late"),
    (date(2026, 12, 18), 0, "late"), (date(2026, 11, 1), 0, "stale")])
def test_freshness(latest, failures, expected):
    assert climate.freshness_status(latest, date(2026, 12, 30), 8, 15, failures) == expected


def test_agreement_scores():
    g = np.tile([0.0, 10.0], 20)
    a = climate.agreement(g, g + 1)
    assert a["bias_mm"] == 1.0 and a["rmse_mm"] == 1.0 and a["correlation"] == 1.0 and a["wet_day_detection"] == 1.0
    assert climate.agreement(g[:5], g[:5])["status"] == "insufficient_pairs"


def test_promotion_is_refused_in_demo_mode():
    with pytest.raises(PermissionError):
        climate.promote(None)


# ------------------------------------------------------------------ vulnerability


def _sectors():
    names = [n for p in vulnerability_config()["pillars"].values() for n in p["indicators"]]
    return pd.DataFrame({n: np.arange(1.0, 6.0) for n in names})


def test_vulnerability_follows_indicator_direction():
    df = _sectors()
    base = vulnerability(df)["index"]
    steeper = df.copy()
    steeper.loc[0, "steep_area_fraction"] = 99
    greener = df.copy()
    greener.loc[0, "tree_cover"] = 99
    assert vulnerability(steeper)["index"][0] > base[0] > vulnerability(greener)["index"][0]
    assert base.between(0, 100).all()


def test_missing_indicator_gives_no_index_instead_of_a_low_one():
    df = _sectors()
    df.loc[2, "drainage_density"] = np.nan
    v = vulnerability(df)
    assert np.isnan(v["index"][2]) and pd.isna(v.vulnerability_class[2])


# ------------------------------------------------------------------ features, drift, scenarios


def test_antecedent_index_decays_and_fills_gaps():
    obs = np.zeros((40, 2))
    obs[39, 0], obs[29, 1] = 10.0, 10.0
    a = antecedent_index(obs, 39)
    assert a[0] == pytest.approx(10.0) and a[1] == pytest.approx(10 * 0.9**10)
    const = np.full((40, 1), 5.0)
    full = antecedent_index(const, 39)[0]
    const[35] = np.nan
    assert antecedent_index(const, 39)[0] == pytest.approx(full)
    assert np.isnan(antecedent_index(np.full((40, 1), np.nan), 39)[0])


def test_drift_flags_a_shift_but_not_an_ordinary_month():
    rng = np.random.default_rng(0)
    days = pd.date_range("2015-12-01", "2021-12-31")
    tr = pd.DataFrame({"issue_date": np.repeat(days, 40)})
    tr["rain"] = rng.gamma(2, 10, len(tr))
    ref = monitoring.reference_distribution(tr, ["rain"])
    same = pd.DataFrame({"month": 12, "rain": rng.gamma(2, 10, 1000)})
    assert monitoring.drift(ref, same)[0]["status"] == "normal"
    assert monitoring.drift(ref, same.assign(rain=same.rain * 3))[0]["status"] == "unusual"


def test_simpler_model_wins_a_near_tie():
    from app.services.risk_model import choose

    assert choose(["simple", "complex"], {"simple": {"pr_auc": 0.317}, "complex": {"pr_auc": 0.318}}) == "simple"
    assert choose(["simple", "complex"], {"simple": {"pr_auc": 0.30}, "complex": {"pr_auc": 0.35}}) == "complex"


def test_scenario_keeps_derived_inputs_consistent():
    X = pd.DataFrame({"forecast_72h_mm": [20.0], "forecast_72h_percentile": [20.0], "observed_7d_mm": [30.0],
                      "rain_on_steep_mm": [10.0], "elevation_m": [1800.0]}, index=[5])
    Z = scenarios.apply(X, np.array([0.5]), {5: np.arange(100.0)}, forecast_multiplier=2, forecast_add_mm=10, antecedent_multiplier=1.5)
    assert Z.forecast_72h_mm[5] == 50 and Z.rain_on_steep_mm[5] == 25 and Z.observed_7d_mm[5] == 45
    assert Z.forecast_72h_percentile[5] == 51 and Z.elevation_m[5] == 1800
    assert X.forecast_72h_mm[5] == 20  # the input is not modified


# ------------------------------------------------------------------ photos


def test_photo_is_reencoded_without_exif():
    from PIL import Image

    from app.api.reports import clean_image

    img = Image.new("RGB", (3000, 1000), "red")
    exif = Image.Exif()
    exif[0x010F] = "SecretPhone"
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif)
    assert b"SecretPhone" in buf.getvalue()
    out = clean_image(buf.getvalue())
    assert b"SecretPhone" not in out
    assert Image.open(io.BytesIO(out)).size == (1600, 533)


@pytest.mark.parametrize("raw", [b"", b"<script>alert(1)</script>", b"\xff\xd8\xff\xe0 not really a jpeg", b"GIF89a" + b"\0" * 50])
def test_non_images_are_rejected(raw):
    from app.api.reports import clean_image

    with pytest.raises(HTTPException) as e:
        clean_image(raw)
    assert e.value.status_code == 422


# ------------------------------------------------------------------ message delivery


def _delivery(channel="sms"):
    n = Notification(title="3 sectors assessed High or Very High for 9–11 Dec 2026", notification_message="Details", priority="high")
    return NotificationDelivery(channel=channel, destination="+250780000000", notification=n, attempts=0, status="sending")


def _settings(monkeypatch, **kw):
    s = Settings(_env_file=None, **kw)
    monkeypatch.setattr(delivery, "get_settings", lambda: s)
    return s


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


def test_dry_run_contacts_nobody(monkeypatch):
    _settings(monkeypatch)
    monkeypatch.setattr("requests.post", lambda *a, **k: pytest.fail("network used"))
    d = _delivery()
    delivery.attempt(None, d)
    assert d.status == "dry_run" and d.attempts == 1


AT = dict(sms_provider="africastalking", sms_username="r2a", sms_api_key="k")


def test_sms_success_keeps_message_id_and_goes_to_the_right_number(monkeypatch):
    _settings(monkeypatch, **AT)
    seen = {}

    def post(url, data, headers, timeout):
        seen.update(url=url, **data)
        return _Resp(201, {"SMSMessageData": {"Recipients": [{"statusCode": 101, "status": "Success", "messageId": "ATX1"}]}})

    monkeypatch.setattr("requests.post", post)
    d = _delivery()
    delivery.attempt(None, d)
    assert (d.status, d.provider_message_id, seen["to"]) == ("sent", "ATX1", "+250780000000")
    assert "Not an official warning" in seen["message"] and "DEMO" in seen["message"]


def test_temporary_errors_retry_then_fail_and_permanent_errors_do_not_retry(monkeypatch):
    _settings(monkeypatch, **AT)
    monkeypatch.setattr("requests.post", lambda *a, **k: _Resp(503, {}))
    d = _delivery()
    for _ in range(delivery.MAX_ATTEMPTS - 1):
        delivery.attempt(None, d)
        assert d.status == "queued" and d.next_attempt_at > datetime.now(timezone.utc)
    delivery.attempt(None, d)
    assert d.status == "failed"
    monkeypatch.setattr("requests.post", lambda *a, **k: _Resp(401, {}))
    d = _delivery()
    delivery.attempt(None, d)
    assert d.status == "failed" and d.attempts == 1


def test_sms_never_loses_the_caveat_when_shortened(monkeypatch):
    _settings(monkeypatch)
    text = delivery.sms_content(Notification(title="x" * 900, notification_message=""))
    assert len(text) <= 306 and text.endswith("Not an official warning.")


# ------------------------------------------------------------------ security


def test_production_refuses_development_secret():
    with pytest.raises(RuntimeError):
        Settings(_env_file=None, demo_mode=False).check_production()
    Settings(_env_file=None, demo_mode=False, jwt_secret="x" * 40).check_production()
    Settings(_env_file=None, demo_mode=True).check_production()


def test_rate_limit():
    from app.security import rate_limit

    for _ in range(3):
        rate_limit("t", 3, 60)
    with pytest.raises(HTTPException) as e:
        rate_limit("t", 3, 60)
    assert e.value.status_code == 429 and int(e.value.headers["Retry-After"]) > 0
    rate_limit("other", 3, 60)
