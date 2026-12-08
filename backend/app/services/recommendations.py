"""Module D: rule-based recommendation engine.

Recommendations come only from the rule table (recommendation_rules.yaml); nothing is
free-form generated. Each one records the rule that produced it and the reason,
and starts in ``pending`` review status (FR-028 to FR-031).
"""

from __future__ import annotations

from functools import lru_cache

import yaml

from ..config import get_settings
from ..models import Recommendation, RiskAssessment


@lru_cache
def load_rules() -> dict:
    return yaml.safe_load((get_settings().rules_dir / "recommendation_rules.yaml").read_text(encoding="utf-8"))


class _Safe(dict):
    def __missing__(self, key):
        return "n/a"


def _context(a: RiskAssessment, area_name: str, district_name: str, window: str) -> dict:
    f = a.feature_values or {}
    e = (a.impact_summary or {}).get("exposure", {})

    def num(v, fmt="{:,.0f}"):
        return "n/a" if v is None else fmt.format(v)

    return _Safe(
        area=area_name,
        district=district_name,
        category=a.risk_category,
        window=window,
        fc72=num(f.get("forecast_72h_mm")),
        fc_pct=num(f.get("forecast_72h_percentile"), "{:.0f}th"),
        obs7=num(f.get("observed_7d_mm")),
        steep_pct=num(None if f.get("steep_area_fraction") is None else f["steep_area_fraction"] * 100),
        population=num(e.get("population_estimate")),
        population_density=num(e.get("population_density")),
        health=num(e.get("health_facilities")),
        schools=num(e.get("schools")),
        roads_km=num(e.get("main_roads_km"), "{:,.1f}"),
    )


def _matches(when: dict, a: RiskAssessment) -> bool:
    f = a.feature_values or {}
    e = (a.impact_summary or {}).get("exposure", {})
    if a.risk_category not in when.get("categories", []):
        return False
    checks = {
        "min_forecast_72h_mm": f.get("forecast_72h_mm"),
        "min_forecast_pct": f.get("forecast_72h_percentile"),
        "min_obs_7d_mm": f.get("observed_7d_mm"),
        "min_steep_fraction": f.get("steep_area_fraction"),
        "min_population_density": e.get("population_density"),
        "min_health_facilities": e.get("health_facilities"),
        "min_schools": e.get("schools"),
        "min_main_roads_km": e.get("main_roads_km"),
    }
    for key, value in checks.items():
        if key in when and (value is None or value < when[key]):
            return False
    return True


def generate(a: RiskAssessment, area_name: str, district_name: str, window: str) -> list[Recommendation]:
    table = load_rules()
    ctx = _context(a, area_name, district_name, window)
    out = []
    for rule in table["rules"]:
        if not _matches(rule.get("when", {}), a):
            continue
        text = rule["text"].format_map(ctx)
        out.append(Recommendation(
            rule_id=rule["id"],
            recommendation_text=text,
            generated_text=text,
            rationale=rule["rationale"].format_map(ctx),
            recommendation_category=rule["category"],
            priority=rule.get("priority", 2),
            rule_approval_status=table.get("approval_status", "draft"),
            review_status="pending",
        ))
    return out
