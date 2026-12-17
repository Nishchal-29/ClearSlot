"""Public location forecast request and response contracts."""

from datetime import datetime, timedelta
from typing import Annotated, Literal
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from backend.schemas import Latitude, Longitude, hour, utc

Reliability = Literal["high", "moderate", "low", "insufficient_evidence"]
Source = Literal["local_ml_estimate", "regional_api_fallback", "insufficient_evidence"]
Mode = Literal["auto", "local_ml_only", "regional_only"]
Score = Annotated[float, Field(ge=0, le=1)]


class TemporalRequest(BaseModel):
    horizon_hours: int | None = Field(default=None, ge=1, le=6)
    target_time: AwareDatetime | None = None
    start_time: AwareDatetime | None = None
    end_time: AwareDatetime | None = None
    forecast_mode: Mode = "auto"

    @model_validator(mode="after")
    def shape(self):
        has_range = self.start_time is not None or self.end_time is not None
        if sum((self.horizon_hours is not None, self.target_time is not None, has_range)) > 1:
            raise ValueError("Choose one forecast horizon, target timestamp or range")
        if has_range and (self.start_time is None or self.end_time is None or self.start_time > self.end_time):
            raise ValueError("A range requires ordered start and end timestamps")
        for name in ("target_time", "start_time", "end_time"):
            value = getattr(self, name)
            if value is not None:
                if utc(value) != hour(value):
                    raise ValueError("Timestamps must align to an IST hour")
                setattr(self, name, utc(value))
        return self

    def targets(self, now, maximum, default_horizon):
        issue = hour(now)
        if self.target_time:
            targets = [self.target_time]
        elif self.start_time:
            count = int((self.end_time - self.start_time).total_seconds() // 3600) + 1
            if count > maximum:
                raise ValueError("Requested time range contains too many hours")
            targets = [self.start_time + timedelta(hours=index) for index in range(count)]
        else:
            horizon = self.horizon_hours or default_horizon
            if horizon > default_horizon:
                raise ValueError("Relative horizon exceeds the configured limit")
            targets = [issue + timedelta(hours=lead) for lead in range(1, horizon + 1)]
        if targets[0] <= now:
            raise ValueError("Live forecast targets must be in the future")
        return targets


class LocationRequest(TemporalRequest):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    location_id: str = Field(min_length=1, max_length=80)
    location_name: str | None = Field(default=None, min_length=1, max_length=160)
    latitude: Latitude
    longitude: Longitude


class LocationBatch(TemporalRequest):
    locations: list[LocationRequest] = Field(min_length=1, max_length=10)

    def resolved(self):
        time_fields = ("horizon_hours", "target_time", "start_time", "end_time")
        shared = {key: getattr(self, key) for key in time_fields}
        return [LocationRequest.model_validate(
            row.model_dump()
            | (shared if all(getattr(row, key) is None for key in time_fields) else {})
            | ({"forecast_mode": self.forecast_mode} if "forecast_mode" not in row.model_fields_set else {})
        ) for row in self.locations]


class Contribution(BaseModel):
    station_id: str
    station_name: str
    distance_km: float
    observation_age_hours: float
    observed_at: datetime
    forecast_issue_at: datetime
    geographical_applicability: str
    seen_during_training: bool
    raw_weight: Score
    normalized_weight: Score
    horizon_hours: int
    cache_hit: bool = False


class Rejection(BaseModel):
    station_id: str
    reason: str
    distance_km: float


class LocationPoint(BaseModel):
    horizon_hours: int
    valid_at: datetime
    valid_at_ist: datetime | None = None
    source: Source
    pm25: float | None = None
    lower_bound: float | None = None
    upper_bound: float | None = None
    evidence_score: Score = 0
    reliability: Reliability = "insufficient_evidence"
    disagreement: float | None = None
    contributing_stations: list[Contribution] = Field(default_factory=list)
    forecast_issue_at: datetime | None = None
    model_version: str | None = None
    reason: str | None = None
    fallback_reason: str | None = None
    contributing_station_count: int = 0
    evidence_features: dict[str, float | str] = Field(default_factory=dict)
    uncertainty_calibration: str | None = None


class RegionalMetadata(BaseModel):
    provider: Literal["Open-Meteo"] = "Open-Meteo"
    model: Literal["CAMS Global"] = "CAMS Global"
    resolution_km: Literal[45] = 45
    retrieved_at: datetime
    grid_latitude: Latitude
    grid_longitude: Longitude
    attribution: str = "Copernicus Atmosphere Monitoring Service via Open-Meteo"


class LocationForecast(LocationRequest):
    source: Source | Literal["mixed"]
    status: Literal["success", "partial", "insufficient_evidence", "pending", "unsupported_horizon"]
    unit: Literal["ug/m3"] = "ug/m3"
    forecast_issue_at: datetime
    generated_at: datetime
    evidence_score: Score
    reliability: Reliability
    forecasts: list[LocationPoint]
    contributing_stations: list[Contribution]
    rejected_stations: list[Rejection]
    regional: RegionalMetadata | None = None
    warnings: list[str]
    requested_at: datetime
    candidate_station_count: int = 0
    eligible_station_count: int = 0
    observation_acquisition: dict[str, str] = Field(default_factory=dict)
    model_version: str | None = None
    spatial_method: str | None = None
    processing_ms: float = 0
