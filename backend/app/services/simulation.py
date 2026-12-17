"""Synthetic rainfall, forecast and impact generator for DEMONSTRATION ONLY.

There are no authorised Meteo Rwanda observations or MINEMA impact records in the
prototype yet, so this module produces a statistically plausible stand-in:

* daily areal rainfall per sector with Rwanda's bimodal seasons (long rains
  March-May, short rains September-December), wetter in the west and on high
  ground, spatially and temporally correlated;
* 72-hour "hindcast" forecasts (truth plus realistic forecast error);
* rainfall-impact reports driven by rainfall, antecedent wetness, slope and
  population density.

Every value produced here is stored with ``data_kind='simulated'`` and must never
be presented as observed. Replace with real data through the import pipeline.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd
from scipy import stats

# Share of annual rainfall per month (bimodal regime), normalised below.
MONTH_SHARE = np.array([0.08, 0.09, 0.12, 0.15, 0.10, 0.02, 0.01, 0.03, 0.07, 0.10, 0.13, 0.10])
MONTH_SHARE = MONTH_SHARE / MONTH_SHARE.sum()
WET_PROB = np.array([0.45, 0.50, 0.60, 0.70, 0.55, 0.15, 0.08, 0.18, 0.42, 0.58, 0.66, 0.52])
GAMMA_SHAPE = 0.75

SIM_SOURCE = "Rain2Action simulator v1 (synthetic, demonstration only)"


@dataclass
class SimulationResult:
    dates: pd.DatetimeIndex  # observed days (start .. reference_date)
    codes: list[str]
    observed: np.ndarray  # [n_days, n_sectors] mm, NaN = missing
    forecast72: np.ndarray  # [n_days, n_sectors] 72 h accumulation for days d+1..d+3, issued on d
    impacts: pd.DataFrame  # columns: code, event_date, impact_category, severity, description
    scenario_note: str


def _ar1(rng: np.random.Generator, n: int, m: int, phi: float) -> np.ndarray:
    eps = rng.standard_normal((n, m))
    out = np.empty_like(eps)
    out[0] = eps[0]
    s = np.sqrt(1 - phi**2)
    for t in range(1, n):
        out[t] = phi * out[t - 1] + s * eps[t]
    return out


def simulate(
    sectors: pd.DataFrame,
    start: date,
    reference_date: date,
    seed: int = 2026,
    target_impacts_per_year: float = 320.0,
) -> SimulationResult:
    """``sectors`` needs columns: code, district_code, lon, lat, elevation, slope,
    steep_area_fraction, population_density."""
    rng = np.random.default_rng(seed)
    sectors = sectors.reset_index(drop=True)
    n_s = len(sectors)
    horizon = 3
    all_dates = pd.date_range(start, reference_date + timedelta(days=horizon), freq="D")
    n_d = len(all_dates)
    months = all_dates.month.values - 1

    # ---- climatology: mean annual rainfall per sector
    elev = sectors.elevation.fillna(1600).values
    westness = np.clip((30.5 - sectors.lon.values) / 1.6, 0, 1)
    annual = np.clip(950 + 0.40 * (elev - 1600) + 300 * westness, 700, 2000)
    days_in_month = all_dates.days_in_month.values
    p_wet = np.clip(WET_PROB[months][:, None] + 0.08 * westness[None, :], 0.03, 0.92)
    mean_daily = (annual[None, :] * MONTH_SHARE[months][:, None]) / days_in_month[:, None]

    # inter-annual and intra-seasonal modulation (ENSO/IOD-like), shared nationally
    years = all_dates.year.values
    uy = np.unique(years)
    year_factor = dict(zip(uy, rng.lognormal(0, 0.13, len(uy))))
    season_wave = np.exp(0.25 * _ar1(rng, n_d, 1, 0.97)[:, 0])
    mod = np.array([year_factor[y] for y in years]) * season_wave
    mean_daily = mean_daily * mod[:, None]

    # ---- correlated latent field: national + district + sector components
    districts = sectors.district_code.astype("category")
    d_idx = districts.cat.codes.values
    n_dist = len(districts.cat.categories)
    z_nat = _ar1(rng, n_d, 1, 0.55)
    z_west = _ar1(rng, n_d, 1, 0.45)  # regional mode: west vs east systems
    z_dist = _ar1(rng, n_d, n_dist, 0.35)[:, d_idx]
    z_sec = rng.standard_normal((n_d, n_s))
    w_reg = (westness - 0.5)[None, :]
    latent = 0.55 * z_nat + 0.35 * z_west * w_reg * 2 + 0.50 * z_dist + 0.55 * z_sec
    latent /= latent.std()
    u = stats.norm.cdf(latent)

    wet = u > (1 - p_wet)
    uu = np.clip((u - (1 - p_wet)) / p_wet, 1e-6, 1 - 1e-6)
    scale = (mean_daily / p_wet) / GAMMA_SHAPE
    truth = np.where(wet, stats.gamma.ppf(uu, GAMMA_SHAPE, scale=scale), 0.0)

    # ---- scenario for the demo: a wet spell over the north-west, heavy rain ahead
    lon = sectors.lon.values
    lat = sectors.lat.values
    centre = (29.47, -1.72)  # Nyabihu / Rubavu / Ngororero highlands
    dist_km = np.hypot((lon - centre[0]) * 111.0, (lat - centre[1]) * 111.0)
    focus = np.exp(-((dist_km / 38.0) ** 2))
    ref_i = int(np.where(all_dates == pd.Timestamp(reference_date))[0][0])
    truth[ref_i - 13 : ref_i + 1] *= (1 + 1.4 * focus)[None, :]
    truth[ref_i - 13 : ref_i + 1] += (4.0 * focus)[None, :] * (rng.random((14, n_s)) < 0.7)
    for k, peak in enumerate([28.0, 46.0, 24.0], start=1):
        truth[ref_i + k] = truth[ref_i + k] * 0.6 + peak * focus * rng.lognormal(0, 0.18, n_s) + rng.gamma(0.8, 2.2, n_s)
    # a secondary, weaker system over the south-west (Nyamagabe / Nyaruguru)
    sw = np.exp(-((np.hypot((lon - 29.45) * 111.0, (lat + 2.55) * 111.0) / 25.0) ** 2))
    for k, peak in enumerate([12.0, 22.0, 10.0], start=1):
        truth[ref_i + k] += peak * sw * rng.lognormal(0, 0.2, n_s)
    truth = np.round(truth, 1)

    # ---- 72 h hindcasts: truth plus multiplicative error correlated within districts
    acc = np.full((n_d, n_s), np.nan)
    c = np.cumsum(np.vstack([np.zeros((1, n_s)), truth]), axis=0)
    acc[: n_d - horizon] = c[1 + horizon : n_d + 1] - c[1 : n_d + 1 - horizon]  # sum of d+1..d+3
    err_dist = rng.normal(0, 0.30, (n_d, n_dist))[:, d_idx]
    err_sec = rng.normal(0, 0.15, (n_d, n_s))
    fc = acc * np.exp(err_dist + err_sec - 0.5 * (0.30**2 + 0.15**2))
    # occasional missed/false convective events
    miss = rng.random((n_d, n_s)) < 0.03
    fc = np.where(miss, fc * rng.uniform(0.2, 0.6, (n_d, n_s)), fc)
    false = rng.random((n_d, n_s)) < 0.01
    fc = np.where(false, fc + rng.gamma(1.5, 8.0, (n_d, n_s)), fc)
    fc = np.round(np.clip(fc, 0, None), 1)

    # ---- impacts (on every simulated day, incl. the future window: not stored as observed)
    r1 = truth
    r3 = c[1:] - np.vstack([np.zeros((3, n_s)), c[1:-3]])  # sum of d-2..d
    r3 = r3[:n_d]
    sum14 = c[1:] - np.vstack([np.zeros((14, n_s)), c[1:-14]])  # row d: sum of d-13..d
    ante = np.vstack([np.zeros((4, n_s)), sum14[: n_d - 4]])  # row d: sum of d-17..d-4
    steep = sectors.steep_area_fraction.fillna(0.3).values
    slope = sectors.slope.fillna(11).values
    dens = np.log(np.clip(sectors.population_density.fillna(500).values, 50, None))
    z = (0.050 * r3 + 0.030 * r1 + 0.010 * ante + 2.4 * steep[None, :] + 0.03 * slope[None, :]
         + 0.40 * dens[None, :] + 0.0006 * np.maximum(r3 - 40, 0) ** 2)

    observed_days = ref_i + 1
    target_rate = target_impacts_per_year / 365.25 / n_s

    def mean_p(b: float) -> float:
        return float((1 / (1 + np.exp(-(z[:observed_days] + b)))).mean())

    lo, hi = -30.0, 5.0
    for _ in range(50):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if mean_p(mid) < target_rate else (lo, mid)
    p_imp = 1 / (1 + np.exp(-(z + (lo + hi) / 2)))
    occurs = rng.random((n_d, n_s)) < p_imp
    di, si = np.nonzero(occurs)
    cats = []
    for d, s in zip(di, si):
        rr = rng.random()
        if steep[s] > 0.35 and rr < 0.55:
            cats.append("landslide")
        elif sectors.population_density.iloc[s] > 1500 and rr < 0.7:
            cats.append("urban_flooding")
        elif rr < 0.85:
            cats.append("flooding")
        else:
            cats.append("infrastructure_damage")
    sev = np.where(p_imp[di, si] > 0.3, "high", np.where(p_imp[di, si] > 0.08, "medium", "low"))
    impacts = pd.DataFrame({
        "code": sectors.code.values[si],
        "event_date": all_dates[di].date,
        "impact_category": cats,
        "severity": sev,
    })
    impacts["description"] = [
        f"Simulated {c.replace('_', ' ')} report ({s} severity)" for c, s in zip(impacts.impact_category, impacts.severity)
    ]
    impacts = impacts[impacts.event_date <= reference_date].reset_index(drop=True)

    # ---- observed series: only up to the reference date, with realistic gaps
    obs = truth[:observed_days].copy()
    obs[rng.random(obs.shape) < 0.003] = np.nan
    # station outage: the last 9 days are missing for one district (shows FR-023)
    outage = sectors.district_code.values == "RW-D-nyamasheke"
    obs[observed_days - 9 :, outage] = np.nan
    # a historical outage
    hit = np.where(all_dates == pd.Timestamp("2019-03-10"))[0]
    gap_start = int(hit[0]) if len(hit) else min(400, observed_days // 3)  # shorter histories: early in the series
    obs[gap_start : gap_start + 20, sectors.district_code.values == "RW-D-kirehe"] = np.nan

    note = (
        "Simulated scenario: a wet fortnight over the north-western highlands (Nyabihu, Rubavu, "
        "Ngororero, Musanze) with heavy rain forecast for the next 72 hours; a weaker system over "
        "the south-west; a rain-gauge outage in Nyamasheke District for the past 9 days."
    )
    return SimulationResult(
        dates=all_dates[:observed_days],
        codes=list(sectors.code.values),
        observed=obs,
        forecast72=fc[:observed_days],
        impacts=impacts,
        scenario_note=note,
    )
