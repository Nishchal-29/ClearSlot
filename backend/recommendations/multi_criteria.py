"""Versioned ranking policy, monitoring summaries and Pareto analysis."""

from functools import lru_cache
from math import fsum, isclose, isfinite
from pathlib import Path
from statistics import mean
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator
import yaml


class Weights(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    peak_penalty_weight: FiniteFloat = Field(ge=0, le=10)
    uncertainty_penalty_weight: FiniteFloat = Field(ge=0, le=10)
    evidence_penalty_scale: FiniteFloat = Field(ge=0, le=200)


class QualityPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    distance_reference_km: FiniteFloat = Field(gt=0)
    freshness_reference_hours: FiniteFloat = Field(gt=0)
    maximum_effective_station_count: int = Field(gt=1)
    freshness_weight: FiniteFloat = Field(ge=0, le=1)
    distance_weight: FiniteFloat = Field(ge=0, le=1)
    station_coverage_weight: FiniteFloat = Field(ge=0, le=1)

    @model_validator(mode="after")
    def normalized(self):
        if not isclose(self.freshness_weight + self.distance_weight + self.station_coverage_weight, 1):
            raise ValueError("Monitoring quality weights must sum to one")
        return self


class DecisionPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: str
    preferred_strategy: Literal["balanced"]
    balanced: Weights
    monitoring_quality: QualityPolicy
    pareto_enabled: bool


class CostBreakdown(BaseModel):
    mean_pm25_component: FiniteFloat
    peak_penalty: FiniteFloat
    uncertainty_penalty: FiniteFloat
    evidence_penalty: FiniteFloat

    @property
    def total(self):
        return fsum(self.model_dump().values())


@lru_cache(maxsize=4)
def load_decision_policy(path=Path("configs/recommendations.yaml")):
    return DecisionPolicy.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))


def usable(value):
    return value is not None and isfinite(value) and value >= 0


def summarize_monitoring(points, assessed_at):
    donors = [donor for point in points for donor in point.contributing_stations]
    ages = [d.observation_age_hours for d in donors]
    distances = [d.distance_km for d in donors]
    disagreement = [p.disagreement for p in points]
    issues = [d.forecast_issue_at for d in donors]
    weighted_ages, weighted_distances, counts = [], [], []
    for point in points:
        hourly = point.contributing_stations
        weights = [d.normalized_weight for d in hourly]
        if not isclose(fsum(weights), 1, abs_tol=1e-7):
            continue
        effective = 1 / fsum(w*w for w in weights)
        counts.append(effective)
        if all(usable(d.observation_age_hours) for d in hourly):
            weighted_ages.append(fsum(d.normalized_weight*d.observation_age_hours for d in hourly))
        if all(usable(d.distance_km) for d in hourly):
            weighted_distances.append(fsum(d.normalized_weight*d.distance_km for d in hourly))

    def complete(values, statistic):
        return statistic(values) if values and all(usable(x) for x in values) else None

    def hourly_summary(values, statistic):
        return complete(values, statistic) if len(values) == len(points) else None

    origin_age = ((assessed_at - min(issues)).total_seconds()/3600 if assessed_at and issues else None)
    return dict(max_observation_age_hours=complete(ages,max), mean_observation_age_hours=complete(ages,mean),
                weighted_mean_observation_age_hours=hourly_summary(weighted_ages,mean),
                nearest_station_distance_km=complete(distances,min),
                weighted_mean_station_distance_km=hourly_summary(weighted_distances,mean),
                max_weighted_station_distance_km=hourly_summary(weighted_distances,max),
                unique_contributing_station_count=len({d.station_id for d in donors}) if donors else None,
                min_effective_station_count=hourly_summary(counts,min),
                mean_effective_station_count=hourly_summary(counts,mean),
                mean_station_disagreement=complete(disagreement,mean),
                max_station_disagreement=complete(disagreement,max),
                forecast_age_hours=origin_age if usable(origin_age) else None)


def decomposed_quality(age, distance, effective_count, policy):
    if not all(usable(x) for x in (age, distance, effective_count)):
        return None
    coverage = min(1, max(0, (effective_count - 1)/(policy.maximum_effective_station_count - 1)))
    return fsum((policy.freshness_weight*min(1, age/policy.freshness_reference_hours),
                 policy.distance_weight*min(1, distance/policy.distance_reference_km),
                 policy.station_coverage_weight*(1-coverage)))


def cost_breakdown(mean_pm25, peak_pm25, lower, upper, deficit, weights):
    if not all(usable(v) for v in (mean_pm25, peak_pm25, lower, upper, deficit)):
        return None
    if not (lower <= mean_pm25 <= upper and mean_pm25 <= peak_pm25 and deficit <= 1):
        return None
    return CostBreakdown(mean_pm25_component=mean_pm25,
                         peak_penalty=weights.peak_penalty_weight*(peak_pm25-mean_pm25),
                         uncertainty_penalty=weights.uncertainty_penalty_weight*(upper-lower),
                         evidence_penalty=weights.evidence_penalty_scale*deficit)


def pareto_indices(objectives):
    """Equal objective vectors are jointly nondominated."""
    return {i for i, point in enumerate(objectives) if point is not None and not any(
        other is not None and all(a <= b for a,b in zip(other,point))
        and any(a < b for a,b in zip(other,point)) for other in objectives)}
