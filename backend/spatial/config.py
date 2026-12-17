"""Spatial policy with deployment defaults in configs/spatial.yaml."""

from pathlib import Path
from typing import Literal
from pydantic import BaseModel, Field, model_validator
import yaml


class SpatialSettings(BaseModel):
    search_radius_km: float = Field(default=50, gt=0, le=50)
    max_contributing_stations: int = Field(default=5, ge=1, le=5)
    max_observation_age_hours: float = Field(default=6, gt=0, le=6)
    preferred_observation_age_hours: float = Field(default=2, gt=0)
    distance_decay_km: float = Field(default=5, gt=0)
    freshness_decay_hours: float = Field(default=2, gt=0)
    max_forecast_horizon_hours: int = Field(default=6, ge=1, le=6)
    max_forecast_age_hours: float = Field(default=3, gt=0, le=6)
    candidate_limit: int = Field(default=10, ge=5, le=20)
    batch_size: int = Field(default=5, ge=1, le=10)
    discovery_seconds: float = Field(default=5, gt=0)
    forecast_seconds: float = Field(default=7, gt=0)
    regional_seconds: float = Field(default=5, gt=0)
    bootstrap_seconds: float = Field(default=3, gt=0, le=5)
    bootstrap_limit: int = Field(default=2, ge=0, le=3)
    bootstrap_cooldown_seconds: int = Field(default=900, ge=60)
    maximum_target_count: int = Field(default=12, ge=6, le=24)
    regional_horizon_hours: int = Field(default=48, ge=6, le=48)
    discovery_ttl_seconds: int = Field(default=900, ge=1)
    regional_ttl_seconds: int = Field(default=600, ge=1)
    minimum_raw_weight: float = Field(default=.015, gt=0, le=1)
    low_threshold: float = Field(default=.15, gt=0, le=1)
    moderate_threshold: float = Field(default=.35, gt=0, le=1)
    high_threshold: float = Field(default=.65, gt=0, le=1)
    disagreement_multiplier: float = Field(default=1, ge=0)
    distance_margin_per_km: float = Field(default=1, ge=0)
    spatial_method: Literal["nearest_station", "equal_weight", "inverse_distance",
                            "exponential_distance", "distance_freshness", "robust_weighted"] = "distance_freshness"
    calibration_version: str = "heuristic-v1"
    interval_padding: dict[int, float] = Field(default_factory=dict)

    @model_validator(mode="after")
    def coherent(self):
        if not self.low_threshold < self.moderate_threshold < self.high_threshold:
            raise ValueError("Evidence thresholds must be strictly ordered")
        if self.preferred_observation_age_hours > self.max_observation_age_hours:
            raise ValueError("Preferred freshness exceeds maximum observation age")
        if self.discovery_seconds + self.forecast_seconds + self.regional_seconds + self.bootstrap_seconds > 20:
            raise ValueError("Spatial request budget exceeds 20 seconds")
        if any(lead not in range(1,7) or not 0 <= value < float("inf")
               for lead,value in self.interval_padding.items()):
            raise ValueError("Invalid horizon calibration padding")
        return self


def load_spatial(path):
    with Path(path).open(encoding="utf-8") as source:
        return SpatialSettings.model_validate(yaml.safe_load(source)["spatial"])
