"""Unit tests that need no database: rainfall maths, classification, rules, security, simulation."""

from datetime import date, datetime, timezone

import numpy as np
import pandas as pd
import pytest

from app.models import RiskAssessment
from app.security import create_access_token, hash_password, verify_password
from app.services import ingestion
from app.services import recommendations as rec
from app.services.features import rolling_sum, percentile_of
from app.services.rainfall import accumulation, historical_comparison
from app.services.risk_model import categorize, evaluate, risk_config


# ------------------------------------------------------------------ rainfall analysis


def _series(values, start="2020-01-01"):
    d = pd.date_range(start, periods=len(values), freq="D")
    return pd.DataFrame({"date": d, "rainfall_mm": values, "coverage": 1.0, "data_kind": "observed"})


def test_accumulation_sums_period_and_reports_gaps():
    s = _series([1.0, 2.0, np.nan, 4.0, 5.0])
    out = accumulation(s, date(2020, 1, 5), 3)
    assert out["total_mm"] == 9.0
    assert out["days_with_data"] == 2 and out["complete"] is False


def test_historical_comparison_ranks_current_period():
    # 10 years of 1 mm/day, then an exceptionally wet final week
    days = pd.date_range("2010-01-01", "2020-01-10", freq="D")
    vals = np.ones(len(days))
    vals[-7:] = 20.0
    s = pd.DataFrame({"date": days, "rainfall_mm": vals, "coverage": 1.0, "data_kind": "observed"})
    h = historical_comparison(s, date(2020, 1, 10), 7)
    assert h["status"] == "ok"
    assert h["years_compared"] == 10
    assert h["rank"] == 1 and h["percentile"] == 100.0
    assert h["label"] == "exceptionally wet"
    assert h["ratio_to_mean"] == pytest.approx(20.0)


def test_historical_comparison_needs_enough_years():
    s = _series([1.0] * 400, start="2019-01-01")
    assert historical_comparison(s, date(2020, 1, 31), 7)["status"] == "insufficient_history"


def test_rolling_sum_counts_missing_days():
    arr = np.array([[1.0], [np.nan], [3.0], [4.0]])
    s, c = rolling_sum(arr, 3)
    assert s[3, 0] == 7.0 and c[3, 0] == 2
    assert c[0, 0] == 0  # incomplete window at start


def test_percentile_requires_history():
    assert np.isnan(percentile_of(np.arange(5.0), 3.0))
    assert percentile_of(np.arange(100.0), 49.5) == 50.0


# ------------------------------------------------------------------ classification


def test_categorize_uses_configured_cutoffs_and_never_maps_missing_to_low():
    cfg = risk_config()
    cuts = {c["name"]: c["min_probability"] for c in cfg["risk_categories"]}
    assert categorize(0.0, cfg) == "Low"
    assert categorize(cuts["Moderate"], cfg) == "Moderate"
    assert categorize(cuts["High"] + 1e-6, cfg) == "High"
    assert categorize(0.99, cfg) == "Very High"
    assert categorize(None, cfg) == "Insufficient Data"
    assert categorize(float("nan"), cfg) == "Insufficient Data"


def test_risk_config_is_marked_placeholder():
    assert risk_config()["approval_status"] == "placeholder"


def test_evaluate_reports_confusion_matrix():
    y = np.array([0, 0, 1, 1, 0, 1, 0, 0, 0, 0])
    p = np.array([0.01, 0.02, 0.5, 0.2, 0.3, 0.01, 0.0, 0.05, 0.04, 0.02])
    m = evaluate(y, p, risk_config())
    cm = m["at_threshold"]["High+"]["confusion_matrix"]
    assert cm["tp"] + cm["fn"] == 3
    assert 0 <= m["brier"] <= 1 and len(m["reliability"]) >= 1


# ------------------------------------------------------------------ recommendation rules


def _assessment(category, **features):
    a = RiskAssessment(risk_category=category, feature_values={"forecast_72h_mm": 90, "forecast_72h_percentile": 99,
                                                               "observed_7d_mm": 80, "steep_area_fraction": 0.5, **features})
    a.impact_summary = {"exposure": {"population_density": 2500, "health_facilities": 2, "schools": 1, "main_roads_km": 12,
                                     "population_estimate": 40000}}
    return a


def test_rules_only_fire_for_their_categories():
    low = rec.generate(_assessment("Low"), "Sector A", "District B", "9–11 Dec 2026")
    assert low == []
    vh = rec.generate(_assessment("Very High"), "Sector A", "District B", "9–11 Dec 2026")
    ids = {r.rule_id for r in vh}
    assert {"MON-01", "DRN-01", "SLP-01", "SAT-01", "INF-01", "HLT-01", "COM-01"} <= ids
    assert "COM-02" not in ids  # High-only rule


def test_rules_respect_conditions_and_explain_themselves():
    a = _assessment("High", steep_area_fraction=0.1, observed_7d_mm=5)
    out = rec.generate(a, "Sector A", "District B", "9–11 Dec 2026")
    ids = {r.rule_id for r in out}
    assert "SLP-01" not in ids and "SAT-01" not in ids
    for r in out:
        assert r.review_status == "pending"
        assert r.rationale and "{" not in r.recommendation_text and "{" not in r.rationale
        assert r.rule_approval_status == "draft"


def test_missing_exposure_value_does_not_trigger_rule():
    a = _assessment("High")
    a.impact_summary["exposure"]["main_roads_km"] = None
    assert "INF-01" not in {r.rule_id for r in rec.generate(a, "S", "D", "w")}


# ------------------------------------------------------------------ security


def test_password_hashing_roundtrip():
    h = hash_password("correct horse battery")
    assert h != "correct horse battery"
    assert verify_password("correct horse battery", h)
    assert not verify_password("wrong", h)


def test_jwt_contains_subject_and_role():
    import jwt

    from app.config import get_settings
    from app.models import User

    t = create_access_token(User(user_id=7, role="meteorologist"))
    s = get_settings()
    payload = jwt.decode(t, s.jwt_secret, algorithms=[s.jwt_algorithm])
    assert payload["sub"] == "7" and payload["role"] == "meteorologist"


# ------------------------------------------------------------------ ingestion parsing


def test_read_table_normalises_column_aliases():
    df = ingestion.read_table(b"Station,Lat,Lon,Time,Rain\nX,-1.9,30.0,2026-12-01,3.2\n", "csv")
    assert {"station_id", "latitude", "longitude", "observation_time", "rainfall_mm"} <= set(df.columns)


def test_detect_format():
    assert ingestion.detect_format("chirps.2026.12.01.tif") == "geotiff"
    assert ingestion.detect_format("x.nc") == "netcdf"
    assert ingestion.detect_format("x.geojson") == "geojson"


def test_rain_validation_flags_negative_implausible_and_suspect():
    df = pd.DataFrame({"rainfall_mm": ["5", "-1", "500", "abc", "", "170"]})
    v = ingestion.ValidationResult(rows_total=6, accepted=pd.Series(True, index=df.index), suspect=pd.Series(False, index=df.index))
    ingestion._rain(df, v)
    kinds = {(i["row"] - 2, i["issue"]) for i in v.issues}
    assert (1, "invalid_value") in kinds
    assert (2, "anomalous_value") in kinds
    assert (3, "invalid_number") in kinds
    assert (4, "missing_value") in kinds
    assert (5, "suspect_value") in kinds
    assert v.accepted.tolist() == [True, False, False, False, False, True]
    assert bool(v.suspect.iloc[5])


def test_future_timestamps_rejected():
    df = pd.DataFrame({"t": ["2026-12-01T06:00", "2030-01-01T00:00", "not a date"]})
    v = ingestion.ValidationResult(rows_total=3, accepted=pd.Series(True, index=df.index), suspect=pd.Series(False, index=df.index))
    ingestion._time(df, "t", v, datetime(2026, 12, 8, tzinfo=timezone.utc))
    assert v.accepted.tolist() == [True, False, False]


# ------------------------------------------------------------------ simulation


def test_simulation_is_reproducible_and_bimodal():
    from app.services.simulation import simulate

    sectors = pd.DataFrame({
        "code": [f"S{i}" for i in range(6)], "district_code": ["RW-D-a", "RW-D-a", "RW-D-b", "RW-D-b", "RW-D-nyamasheke", "RW-D-c"],
        "lon": [29.3, 29.4, 30.0, 30.1, 29.1, 30.6], "lat": [-1.7, -1.8, -1.9, -2.0, -2.3, -2.1],
        "elevation": [2200, 2100, 1500, 1550, 1700, 1400], "slope": [18, 16, 8, 9, 14, 5],
        "steep_area_fraction": [0.6, 0.5, 0.2, 0.2, 0.4, 0.05], "population_density": [400, 600, 3000, 2500, 500, 300],
    })
    a = simulate(sectors, date(2016, 1, 1), date(2020, 12, 8), seed=1, target_impacts_per_year=30)
    b = simulate(sectors, date(2016, 1, 1), date(2020, 12, 8), seed=1, target_impacts_per_year=30)
    assert np.allclose(np.nan_to_num(a.observed), np.nan_to_num(b.observed))
    monthly = pd.Series(np.nanmean(a.observed, axis=1), index=a.dates).groupby(a.dates.month).mean()
    assert monthly[4] > 2 * monthly[7]  # April (long rains) much wetter than July (dry season)
    assert np.isnan(a.observed[-1, 4])  # outage district has missing recent data
    assert (a.observed[~np.isnan(a.observed)] >= 0).all()
