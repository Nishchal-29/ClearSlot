"""Transport and persistence contracts for online inference."""

from datetime import datetime, timedelta, timezone
from math import isfinite
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, model_validator

IST = ZoneInfo("Asia/Kolkata")
Pollutant = Literal["pm25", "pm10"]
Mode = Literal["live", "historical_replay"]
Status = Literal["ok", "stale", "insufficient_data", "unsupported_region", "awaiting_issue_time",
                 "invalid_input", "provider_unavailable", "prediction_failed", "unknown_station"]
StationId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]*:[a-zA-Z0-9_-]{1,60}$")]
Latitude = Annotated[float, Field(ge=-90, le=90, allow_inf_nan=False)]
Longitude = Annotated[float, Field(ge=-180, le=180, allow_inf_nan=False)]


def utc(value: str | datetime) -> datetime:
    dt = datetime.fromisoformat(value) if isinstance(value, str) else value
    if dt.utcoffset() is None:
        raise ValueError("Timestamp requires an explicit timezone offset")
    return dt.astimezone(timezone.utc)


def stamp(value: str | datetime) -> str:
    return utc(value).isoformat(timespec="microseconds")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def hour(value: datetime) -> datetime:
    return utc(utc(value).astimezone(IST).replace(minute=0, second=0, microsecond=0))


class Station(BaseModel):
    station_id: StationId
    provider: str = "openaq"
    provider_location_id: int | None = None
    name: str
    latitude: Latitude
    longitude: Longitude
    city: str | None = None
    country: str | None = None
    timezone: str = "Asia/Kolkata"
    sensors: dict[Pollutant, int]
    training_station_id: str | None = None
    match_confidence: str = "unmatched"
    status: Literal["active", "inactive"] = "active"
    last_fetch_at: datetime | None = None


class StationView(Station):
    distance_km: float | None = None
    nearest_training_station_km: float | None = None
    geographical_applicability: str
    seen_during_training: bool
    latest_observations: dict[Pollutant, datetime] = {}
    observation_age_hours: float | None = None


class Observation(BaseModel):
    station_id: StationId
    sensor_id: int
    pollutant: Pollutant
    value: Annotated[float, Field(ge=0, allow_inf_nan=False)]
    unit: Literal["ug/m3"] = "ug/m3"
    period_start_at: datetime
    observed_at: datetime
    provider_published_at: datetime | None = None
    first_seen_at: datetime
    ingested_at: datetime
    source: str = "OpenAQ"
    quality_flags: list[str] = []
    revision: int = 1
    revision_seen_at: datetime | None = None

    @model_validator(mode="after")
    def chronology(self):
        for field in ("period_start_at", "observed_at", "provider_published_at", "first_seen_at",
                      "ingested_at", "revision_seen_at"):
            value = getattr(self, field)
            if value is not None:
                setattr(self, field, utc(value))
        if self.observed_at - self.period_start_at != timedelta(hours=1):
            raise ValueError("Only one-hour pollutant measurements are accepted")
        if self.observed_at > self.first_seen_at or self.first_seen_at > self.ingested_at:
            raise ValueError("Observation, first retrieval and ingestion timestamps are out of order")
        return self

    @property
    def available_at(self):
        return max(self.ingested_at, self.revision_seen_at or self.first_seen_at,
                   self.provider_published_at or self.first_seen_at)


class Quantile(BaseModel):
    horizon_hours: int = Field(ge=1, le=6)
    valid_at: datetime
    pollutant: Literal["pm25"] = "pm25"
    unit: Literal["ug/m3"] = "ug/m3"
    q10: float
    q50: float
    q90: float

    @model_validator(mode="after")
    def quantiles(self):
        values = (self.q10, self.q50, self.q90)
        if not all(map(isfinite, values)) or not 0 <= self.q10 <= self.q50 <= self.q90:
            raise ValueError("Forecast quantiles must be finite, nonnegative and ordered")
        return self


class Quality(BaseModel):
    last_pm25_at: datetime | None = None
    observation_age_hours: float | None = None
    input_completeness: float = Field(default=0, ge=0, le=1)
    geographical_applicability: str = "unknown"
    nearest_training_station_km: float | None = None
    latest_ingestion_at: datetime | None = None


class Uncertainty(BaseModel):
    nominal_interval_coverage: Literal[0.8] = 0.8
    calibration_version: Literal["v2"] = "v2"


class Forecast(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    model_version: str
    artifact_sha256: str
    station_id: StationId
    station_name: str | None = None
    latitude: Latitude | None = None
    longitude: Longitude | None = None
    forecast_issue_at: datetime
    generated_at: datetime
    mode: Mode
    source: Literal["local_ml"] = "local_ml"
    status: Status
    seen_during_training: bool = False
    data_quality: Quality = Field(default_factory=Quality)
    uncertainty: Uncertainty = Field(default_factory=Uncertainty)
    forecasts: list[Quantile] = []
    warnings: list[str] = []
    input_fingerprint: str | None = None

    @model_validator(mode="after")
    def horizon_contract(self):
        leads = [point.horizon_hours for point in self.forecasts]
        if self.status == "ok" and leads != list(range(1, 7)):
            raise ValueError("A successful stored forecast requires all six leads")
        if self.status != "ok" and leads:
            raise ValueError("An abstention cannot contain forecast values")
        for point in self.forecasts:
            if point.valid_at != self.forecast_issue_at + timedelta(hours=point.horizon_hours):
                raise ValueError("Forecast valid time does not match its lead")
        return self


class ForecastView(BaseModel):
    forecast: Forecast
    requested_at: datetime
    forecast_age_hours: float
    cache_hit: bool
    active_forecasts: list[Quantile]


class BatchRequest(BaseModel):
    station_ids: list[StationId] = Field(min_length=1, max_length=50)
    force_refresh: bool = False


class ReplayRequest(BaseModel):
    station_ids: list[StationId] = Field(min_length=1, max_length=50)
    issue_at: datetime


class ObservationPage(BaseModel):
    items: list[Observation]
    next_offset: int | None = None
    station: StationView
